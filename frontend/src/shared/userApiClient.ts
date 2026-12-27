import apiClient from "../utils/apiClientBase";
import { chunked } from "./bulk";
import type { components } from "../generated/api";
import type { User } from "./userStore";

/**
 * The users with these ids, in as many requests as the server's per-request
 * cap needs (a big guild's member list is more than one). Lets a failure
 * through as the original AxiosError: `userStore.fetchUsers` catches it.
 */
export const getUsers = async (ids: string[]): Promise<User[]> => {
  const pages = await Promise.all(
    chunked(ids).map((slice) =>
      apiClient.post<components["schemas"]["BulkUserResponse"]>(
        "/users/bulk",
        { ids: slice } satisfies components["schemas"]["BulkUserRequest"]
      )
    )
  );
  return pages.flatMap((response) => response.data.users);
};
