/**
 * "Your state may be stale, refetch", after a reconnect.
 *
 * For state that has no change number to resume from: friends, guilds, invites
 * and group rosters. Everything else is told what it missed: messages by
 * `resumeChannels` (`messageStore.ts`), and channels, read states and calls by
 * the gateway's snapshot (`snapshot.ts`), refetching here only without one.
 *
 * Stores subscribe at module scope, the same way they subscribe to the event
 * bus, so a refetch happens whether or not the relevant view is mounted.
 */

/**
 * `snapshotApplied`: this connection began with a snapshot, so the stores it
 * fills (`shared/snapshot.ts`) are already current and have nothing to fetch.
 */
type ResyncHandler = (snapshotApplied: boolean) => void;

const handlers = new Set<ResyncHandler>();

/** Subscribe a store to resync. Returns an unsubscribe, mostly for tests. */
export function onResync(handler: ResyncHandler): () => void {
  handlers.add(handler);
  return () => handlers.delete(handler);
}

/**
 * Fired by `WebSocketProvider` when a connection is re-established, never on
 * the first connect: `AppInitializer` has just fetched everything.
 */
export function emitResync(snapshotApplied = false): void {
  handlers.forEach((handler) => {
    try {
      handler(snapshotApplied);
    } catch (error) {
      // One store failing to refetch must not stop the others
      console.error("Resync handler failed", error);
    }
  });
}
