/* eslint-disable react-refresh/only-export-components */
import React, {
  createContext,
  useContext,
  useEffect,
  useState,
  useRef,
  useCallback,
} from "react";
import {
  refreshSession,
  sessionIsOver,
  sessionNeedsRefresh,
} from "../auth/refresh";
import { readSession, restartTab, tabIsStale } from "../auth/sessionStore";
import { eventBus } from "./EventBus";
import { resumeChannels } from "../shared/messageStore";
import { askToResume, resumeAnswered } from "../shared/resume";
import { emitResync } from "../shared/resync";
import { applySnapshot, snapshotUnavailable } from "../shared/snapshot";
import { emitSessionExpired } from "../shared/session";
import { sendUnseen } from "../shared/unseenMessages";
import { EventType, type EventPayload } from "./eventType";

interface WebSocketContextType {
  getWs: () => WebSocket | null;
  isConnected: boolean;
  isConnecting: boolean;
  reconnect: () => void;
  disconnect: () => void;
}

const WebSocketContext = createContext<WebSocketContextType | null>(null);

const INITIAL_RETRY_DELAY = 1000; // 1 second
const MAX_RETRY_DELAY = 30000; // 30 seconds
/**
 * Beyond this the delay is capped, so retries continue for as long as the tab
 * is open. There is deliberately no attempt limit: this used to give up after
 * five tries, about 31 seconds of backoff, leaving a `console.error` and a
 * permanently dead socket. A one minute outage disconnected a client until they
 * reloaded the page, which is not something a user would ever think to do.
 */
const MAX_BACKOFF_EXPONENT = 5;

/**
 * The gateway's answer to a token it will not accept
 * (`WS_1008_POLICY_VIOLATION`, `ws_gateway/src/auth/service.py`).
 *
 * Retrying it *unchanged* is pointless: the token that was refused is the only
 * token this tab has, so every attempt gets the same answer, and the socket
 * used to settle into a 30 second poll against a server that would reject it
 * forever. Since Phase 15 there is a third possibility between "outage" and
 * "signed out" — the access token simply reached the end of its hour while the
 * socket was open, and the gateway closes the socket with 1008 at the token's
 * `exp` (`ws_gateway/src/api/router.py`). So a 1008 is answered by renewing
 * once and reconnecting with the new token, and only a renewal that is itself
 * refused ends the session.
 */
const WS_POLICY_VIOLATION = 1008;

/**
 * The gateway's "try again later" (`WS_1013_TRY_AGAIN_LATER`,
 * `ws_gateway/src/websocket/manager.py`): over the per-user connect rate
 * (30 a minute, a fixed 60 second window) or the per-user socket cap. Retrying
 * within a second or two is guaranteed to be refused again and spends the
 * budget the user's other tabs share, so it waits at least this long, jittered
 * up to twice it, whatever the backoff says.
 */
const WS_TRY_AGAIN_LATER = 1013;
const TRY_AGAIN_LATER_MIN_DELAY = 15000; // 15-30 seconds with jitter

/**
 * How long a socket has to stay open before it counts as a connection.
 *
 * The gateway accepts the handshake *before* it rate-checks and registers the
 * socket, so a refused attempt (1013) or one that fails mid-registration (1011,
 * Redis or Postgres not ready) still fires `onopen` and then closes within
 * milliseconds. Resetting the backoff on `onopen` turned every such refusal into
 * a retry about a second later, each with a full REST resync, and a single
 * looping tab spent the user's whole connect budget and locked their healthy
 * tabs out (2026-11-30 review, R-M1). So a socket is only *established* once it
 * has stayed open this long, or the server has sent it a frame (the gateway only
 * sends after registering, `READY` first). Until then a close is a
 * failed attempt: backoff keeps growing and no resync fires.
 */
const ESTABLISHED_AFTER_MS = 5000;

export const WebSocketProvider: React.FC<{ children: React.ReactNode }> = ({
  children,
}) => {
  const wsRef = useRef<WebSocket | null>(null);
  const [isConnected, setIsConnected] = useState(false);
  const [isConnecting, setIsConnecting] = useState(false);
  const retryTimeoutRef = useRef<number | null>(null);
  const retryCountRef = useRef(0);
  const shouldReconnectRef = useRef(true);
  // Whether the stores may be behind the server, so the next established
  // connection must resync. False on page load: AppInitializer has just fetched
  // everything, so resyncing on the first connect would be wasted work. Set by
  // *any* close, established or not. It used to be "has a connection been
  // established", which a page whose first socket opened and was then refused
  // (1013/1011, or a gateway restart inside `ESTABLISHED_AFTER_MS`) never
  // reached, so the connection that finally established skipped the resync and
  // everything published since the initial fetch was lost (review R2-M1).
  const needsResyncRef = useRef(false);
  // Whether this run of disconnections has already spent a forced renewal. A
  // gateway that refuses a freshly minted token is not refusing it for being
  // stale, so trying again would burn a refresh token per reconnect.
  const renewedForOutageRef = useRef(false);
  // Pending "this socket has stayed open long enough" timer (`ESTABLISHED_AFTER_MS`)
  const establishTimeoutRef = useRef<number | null>(null);
  // A renewal started by `connect` is in flight; a second `connect` (the retry
  // timer, a manual `reconnect`) must not start another socket beside it.
  const renewingRef = useRef(false);
  // Bumped by every `disconnect` and by unmount. An async step that began
  // before a stop (the 1008 renewal) compares it to the value it started with,
  // so it cannot undo the stop by re-arming `shouldReconnectRef` and opening a
  // socket for a provider that was told to stop (`SessionWatch` calls
  // `disconnect` when the session expires).
  const stopGenerationRef = useRef(0);

  const connect = useCallback((justRenewed = false) => {
    if (isConnecting || wsRef.current || renewingRef.current) return;
    // The socket would be the other account's, and what this tab still has to
    // send would be posted in their name.
    if (tabIsStale(readSession())) {
      void restartTab();
      return;
    }

    // The browser sends the access cookie with the upgrade. The page cannot read
    // it, but knows when it expires and renews it first: the gateway refuses an expired token before `accept`,
    // which the browser reports as 1006, not 1008, so the renewal in `onclose`
    // would never run and the tab would retry a dead token (review R2-H1).
    //
    // Expired, about to, or gone (the cookie expires with the token). Renew
    // first, unforced: if another tab or `SessionWatch` already renewed, this
    // just returns the fresh cookie without a request, and nothing is rotated,
    // so it does not touch the once-per-outage forced renewal used by 1008.
    // Skipped straight after a renewal, or a browser clock that runs fast would
    // renew for ever.
    if (!justRenewed && sessionNeedsRefresh(readSession())) {
      renewingRef.current = true;
      void refreshSession()
        // `refreshSession` catches its own request errors; this only guards
        // `renewingRef`, which left set would block every future connect.
        .catch(() => null)
        .then((renewed) => {
          renewingRef.current = false;
          // Unmounted or `disconnect`ed (signed out) while we waited.
          if (!shouldReconnectRef.current) return;
          if (renewed) {
            connect(true);
          } else if (sessionIsOver()) {
            // The renewal was refused: the session really is over. Same ending
            // as a refused renewal after 1008.
            shouldReconnectRef.current = false;
            emitSessionExpired();
          } else {
            // A 429, a 5xx or no answer: an outage, not an expiry. Back off and
            // try again; the next attempt re-reads the cookie and renews again
            // if it still needs to.
            scheduleReconnect();
          }
        });
      return;
    }

    setIsConnecting(true);
    console.log("Creating new WebSocket connection...");

    const protocol = window.location.protocol === "https:" ? "wss" : "ws";
    const host = window.location.host;
    const newWs = new WebSocket(`${protocol}://${host}/ws`);

    // Whether this socket has proven itself (`ESTABLISHED_AFTER_MS`). Only an
    // established connection ends the outage: resets backoff, re-arms the
    // one-per-outage renewal, and resyncs.
    let established = false;
    const clearEstablishTimeout = () => {
      if (establishTimeoutRef.current) {
        clearTimeout(establishTimeoutRef.current);
        establishTimeoutRef.current = null;
      }
    };
    const markEstablished = (snapshotApplied = false, keepsIds = false) => {
      if (established || wsRef.current !== newWs) return;
      established = true;
      clearEstablishTimeout();
      console.log("✅ WebSocket connection established");
      retryCountRef.current = 0;
      // The outage is over, so the next one may renew again.
      renewedForOutageRef.current = false;

      // Anything published while the socket was down was delivered to nobody
      // and is not retried anywhere, so the client has to assume it is behind.
      if (needsResyncRef.current) {
        needsResyncRef.current = false;
        console.log("🔁 Reconnected, resyncing stores");
        emitResync(snapshotApplied);
      }
      // What went into the last socket and never came back. Anything the server
      // did save, it ignores.
      sendUnseen(newWs, keepsIds);
      // On the first connection too: a page opened on a conversation may have
      // loaded its messages before this socket could deliver the next one.
      resumeChannels((cursors) =>
        askToResume((frame) => newWs.send(frame), cursors)
      );
    };

    newWs.onopen = () => {
      console.log("✅ WebSocket opened");
      setIsConnected(true);
      setIsConnecting(false);
      // Not yet a connection: the gateway may still refuse it (see
      // `ESTABLISHED_AFTER_MS`). Backoff and resync wait for `markEstablished`.
      clearEstablishTimeout();
      establishTimeoutRef.current = setTimeout(
        () => markEstablished(),
        ESTABLISHED_AFTER_MS
      );
    };

    newWs.onmessage = (msg) => {
      // A frame from the server means the gateway registered this socket.
      try {
        const data = JSON.parse(msg.data);
        if (data.event_type === EventType.READY) {
          // Replaces whole stores, so never from a socket already let go of:
          // the next account may have signed in since.
          if (wsRef.current !== newWs) return;
          if (data.snapshot) applySnapshot(data.snapshot);
          else snapshotUnavailable();
          markEstablished(Boolean(data.snapshot), data.keeps_ids === true);
          return;
        }
        if (data.event_type === EventType.RESUMED) {
          if (wsRef.current === newWs) resumeAnswered(data.channels);
          return;
        }
        markEstablished();
        eventBus.emit(data as EventPayload);
        console.log("🔔 Message received:", data);
      } catch (err) {
        console.error("❌ Invalid WS event", err);
      }
    };

    newWs.onerror = (error) => {
      console.error("⚠️ WebSocket error:", error);
      setIsConnecting(false);
    };

    newWs.onclose = (event) => {
      console.log("❌ WebSocket closed:", event.code, event.reason);
      // A socket this provider has already let go of: `disconnect` cleared
      // `wsRef` and closed it, and the close reports later, by which time a
      // `reconnect` may have opened its replacement. Everything below is about
      // the *current* socket — clearing `wsRef` would orphan the replacement
      // (still open, receiving events, but invisible to `getWs` and never
      // closed), the shared establish timer is the replacement's, and
      // scheduling a reconnect would open a second live socket beside it.
      if (wsRef.current !== newWs) return;
      if (!established) snapshotUnavailable();
      resumeAnswered({});
      // A close before `markEstablished` is a failed attempt: `retryCountRef`
      // was never reset, so `scheduleReconnect` keeps growing the delay.
      clearEstablishTimeout();
      setIsConnected(false);
      setIsConnecting(false);
      wsRef.current = null;
      // Whatever closed it, events may now be published that this tab never
      // receives, and a failed attempt leaves the same gap as a dropped
      // connection. (The unmount cleanup detaches this handler first, so
      // StrictMode's double mount does not count.)
      needsResyncRef.current = true;

      // A refused token is not an outage, and no amount of waiting fixes it —
      // but a *renewed* token might be accepted.
      //
      // `force`, because the gateway has just contradicted the only evidence
      // the client had. `sessionNeedsRefresh` goes by the token's `exp`, and a
      // token can be refused while that still looks fine — clock skew between
      // the two services, a rotated `SECRET_KEY`, or env files that drifted
      // apart. Without forcing, the renewal returned the same refused token
      // and the socket reconnected with it forever.
      //
      // Once per outage, because forcing is a real rotation. If the *renewed*
      // token is refused too, renewing is not the answer and this is an outage
      // like any other: fall through to backoff rather than spending a refresh
      // token per attempt.
      if (event.code === WS_POLICY_VIOLATION && !renewedForOutageRef.current) {
        renewedForOutageRef.current = true;
        shouldReconnectRef.current = false;
        const generation = stopGenerationRef.current;
        void refreshSession({ force: true }).then((renewed) => {
          // `disconnect`ed (signed out, session expired) or unmounted while
          // the renewal was in flight: stay stopped. Re-arming here opened a
          // socket after the provider had been told to stop.
          if (stopGenerationRef.current !== generation) return;
          shouldReconnectRef.current = true;
          if (!renewed) {
            if (sessionIsOver()) {
              shouldReconnectRef.current = false;
              emitSessionExpired();
            } else {
              // Nothing was rotated, so nothing was spent. Left set, the next
              // refusal would skip renewal and this tab would retry the refused
              // token until someone reloaded it.
              renewedForOutageRef.current = false;
              scheduleReconnect();
            }
            return;
          }
          retryCountRef.current = 0;
          connect(true);
        });
        return;
      }

      // Keep trying for as long as the tab is open. The delay is capped, so
      // this settles into a poll rather than growing without bound.
      if (shouldReconnectRef.current) {
        scheduleReconnect(
          event.code === WS_TRY_AGAIN_LATER ? TRY_AGAIN_LATER_MIN_DELAY : 0
        );
      }
    };

    wsRef.current = newWs;
  }, [isConnecting]);

  // `minDelay`: a floor the server asked for (1013), jittered from `minDelay`
  // to twice it so refused tabs do not come back together.
  const scheduleReconnect = useCallback((minDelay = 0) => {
    if (retryTimeoutRef.current) {
      clearTimeout(retryTimeoutRef.current);
    }

    retryCountRef.current++;
    const exponent = Math.min(retryCountRef.current - 1, MAX_BACKOFF_EXPONENT);
    const base = Math.min(
      INITIAL_RETRY_DELAY * Math.pow(2, exponent),
      MAX_RETRY_DELAY
    );
    // Full jitter. Without it every client of a restarted gateway waits the
    // same 1s, 2s, 4s and reconnects in lockstep, so the instance coming back
    // takes the entire herd at once — and each of them then fires a resync.
    // Spreading the retries over the window is what stops a restart turning
    // into a self-inflicted load spike.
    const backoff = Math.round(base / 2 + Math.random() * (base / 2));
    const floor = minDelay > 0 ? Math.round(minDelay + Math.random() * minDelay) : 0;
    const delay = Math.max(backoff, floor);

    console.log(
      `🔄 Scheduling reconnection attempt ${retryCountRef.current} in ${delay}ms`
    );

    retryTimeoutRef.current = setTimeout(() => {
      if (shouldReconnectRef.current) {
        connect();
      }
    }, delay);
  }, [connect]);

  const disconnect = useCallback(() => {
    console.log("🔌 Closing WebSocket connection");
    shouldReconnectRef.current = false;
    stopGenerationRef.current++;
    retryCountRef.current = 0;

    if (retryTimeoutRef.current) {
      clearTimeout(retryTimeoutRef.current);
      retryTimeoutRef.current = null;
    }
    if (establishTimeoutRef.current) {
      clearTimeout(establishTimeoutRef.current);
      establishTimeoutRef.current = null;
    }

    if (wsRef.current) {
      // Its `onclose` reports later and, `wsRef` no longer pointing at it,
      // ignores it (see `onclose`), so the gap is recorded here instead.
      needsResyncRef.current = true;
      wsRef.current.close();
      wsRef.current = null;
    }
    setIsConnected(false);
    setIsConnecting(false);
  }, []);

  const reconnect = useCallback(() => {
    console.log("🔄 Manual reconnection requested");
    retryCountRef.current = 0;
    shouldReconnectRef.current = true;

    if (wsRef.current) {
      wsRef.current.close();
    } else {
      connect();
    }
  }, [connect]);

  useEffect(() => {
    shouldReconnectRef.current = true;
    connect();

    return () => {
      console.log("Cleaning up WebSocket connection");
      shouldReconnectRef.current = false;
      stopGenerationRef.current++;

      if (retryTimeoutRef.current) {
        clearTimeout(retryTimeoutRef.current);
      }
      if (establishTimeoutRef.current) {
        clearTimeout(establishTimeoutRef.current);
      }

      if (wsRef.current) {
        // Detach first: a socket closed mid-handshake (React's dev-mode double
        // mount does exactly this) would otherwise report an error and queue a
        // reconnect for a provider that no longer exists.
        const socket = wsRef.current;
        wsRef.current = null;
        socket.onopen = null;
        socket.onmessage = null;
        socket.onerror = null;
        socket.onclose = null;
        socket.close();
      }
    };
  }, []); // Only run on mount

  const contextValue: WebSocketContextType = {
    getWs: () => wsRef.current,
    isConnected,
    isConnecting,
    reconnect,
    disconnect,
  };

  return (
    <WebSocketContext.Provider value={contextValue}>
      {children}
    </WebSocketContext.Provider>
  );
};

export const useWebSocket = () => {
  const context = useContext(WebSocketContext);
  if (!context) {
    throw new Error("useWebSocket must be used within a WebSocketProvider");
  }
  return context;
};
