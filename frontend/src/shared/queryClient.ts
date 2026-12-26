import { QueryClient, type QueryKey } from "@tanstack/react-query";

/**
 * Server state whose rule is "the latest answer wins": an event only says a
 * list has changed, and the list is read again. Messages, unread counts and
 * calls are not here; they follow the channel counter and the snapshot.
 *
 * `staleTime` limits how often opening a view or coming back to the tab reads
 * a list again. Events do not wait for it.
 */
export const queryClient = new QueryClient({
  defaultOptions: { queries: { staleTime: 30_000, retry: 1 } },
});

/**
 * On entering the signed-in pages. Outside them there is no socket, so nothing
 * marked a list stale: whatever is cached is read again before it is trusted.
 */
export const distrustCache = () =>
  queryClient.invalidateQueries({ refetchType: "none" });

/**
 * Something changed on the server: read these again, now.
 *
 * Any read already running is dropped first, because its answer may be from
 * before the change. `invalidateQueries` alone does that only once a list has
 * loaded; during the first load it would join the running read and keep its
 * answer.
 */
export async function readAgain(queryKey: QueryKey): Promise<void> {
  await queryClient.cancelQueries({ queryKey });
  await queryClient.invalidateQueries({ queryKey });
}

/**
 * A list from the gateway's snapshot. A read still running was asked for before
 * the snapshot and would undo it, so it is dropped. Nothing is lost: a change
 * too late for the snapshot has an event following.
 */
export function setFromSnapshot<T>(queryKey: QueryKey, data: T): void {
  queryClient.setQueryData<T>(queryKey, data);
  void queryClient.cancelQueries({ queryKey, exact: true });
}
