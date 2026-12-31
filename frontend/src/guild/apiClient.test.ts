import { expect, it, vi } from "vitest";
import apiClient from "../shared/apiClientBase";
import { errorText } from "../shared/errors";
import { postCreateGuild } from "./apiClient";

it("keeps the server's reason when a guild cannot be created", async () => {
  vi.spyOn(apiClient, "post").mockRejectedValue({
    response: { status: 409, data: { detail: "You own too many guilds" } },
  });
  const failure = await postCreateGuild({ name: "x", description: "" }).catch((e) => e);
  expect(errorText(failure, "fallback")).toBe("You own too many guilds.");
});
