import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import GuildAuditLog from "./GuildAuditLog";
import { AUDIT_PAGE, type AuditEntry } from "./apiClient";
import { auditText } from "./auditText";

const get = vi.hoisted(() => vi.fn());
vi.mock("../shared/apiClientBase", () => ({ default: { get } }));

const entry = (id: number, over: Partial<AuditEntry> = {}): AuditEntry => ({
  id,
  action: "member_kicked",
  actor_username: "ana",
  target_username: `user${id}`,
  details: {},
  created_at: "2026-12-25T10:00:00Z",
  ...over,
});
const press = (name: string) => act(async () => { fireEvent.click(screen.getByText(name)); });

beforeEach(() => get.mockReset());

it("loads only when asked, then older pages from the last entry", async () => {
  const page = Array.from({ length: AUDIT_PAGE }, (_, i) => entry(100 - i));
  get.mockResolvedValueOnce({ data: page }).mockResolvedValueOnce({ data: [entry(2)] });
  render(<GuildAuditLog guildId="g" />);
  expect(get).not.toHaveBeenCalled();
  await press("Show");
  await press("Show older");
  expect(get).toHaveBeenLastCalledWith("/guilds/g/audit-log", { params: { before: 100 - AUDIT_PAGE + 1 } });
  expect(screen.getAllByText("ana")).toHaveLength(AUDIT_PAGE + 1);
  expect(screen.queryByText("Show older")).toBeNull();
});

it("shows why it could not load, and can be tried again", async () => {
  get.mockRejectedValueOnce({ response: { status: 403, data: { detail: "Only guild admins can see the audit log" } } });
  render(<GuildAuditLog guildId="g" />);
  await press("Show");
  expect(screen.getByRole("alert").textContent).toContain("Only guild admins can see the audit log");
  get.mockResolvedValueOnce({ data: [] });
  await press("Show");
  expect(screen.getByText("Nothing yet.")).toBeTruthy();
});

it.each([
  [{ action: "role_changed", details: { from: "member", to: "admin" } }, "changed user1 from member to admin"],
  [{ action: "message_deleted", details: { channel: "general" } }, "deleted a message by user1 in general"],
  [{ action: "member_banned", target_username: null }, "banned a deleted account"],
  [{ action: "something_new" }, "something new"],
])("reads %o as a sentence", (over, text) => {
  expect(auditText(entry(1, over))).toBe(text);
});
