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

export type ReadOptions = { refetchOnMount: "always" };

/**
 * For `AppInitializer`. Outside the signed-in pages there is no socket, so
 * nothing marked these lists stale: entering again reads them however new.
 */
export const ON_ENTRY: ReadOptions = { refetchOnMount: "always" };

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
