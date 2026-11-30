import { describe, expect, it } from "vitest";
import { errorText, loginErrorText } from "./errors";

const fail = (status: number, detail?: unknown) => ({
  response: { status, data: detail === undefined ? {} : { detail } },
});

describe("errorText", () => {
  it("only blames the network when there is no response", () => {
    expect(errorText(new Error("Network Error"), "x")).toBe(
      "Cannot reach the server. Check your connection."
    );
    expect(errorText(undefined, "x")).toBe(
      "Cannot reach the server. Check your connection."
    );
  });

  it("never shows a 5xx's own text", () => {
    expect(errorText(fail(500, "Internal Server Error"), "x")).toBe(
      "The server is having trouble. Try again in a moment."
    );
    expect(errorText(fail(502, "<html>bad gateway</html>"), "x")).toBe(
      "The server is having trouble. Try again in a moment."
    );
  });

  it("shows a string detail as a sentence", () => {
    expect(errorText(fail(409, "Username already taken"), "x")).toBe(
      "Username already taken."
    );
    expect(errorText(fail(400, "  Already a member!  "), "x")).toBe(
      "Already a member!"
    );
  });

  it("words 422 validation items per field, every field, without repeats", () => {
    const detail = [
      { loc: ["body", "username"], msg: "String should have at least 3 characters" },
      { loc: ["body", "email"], msg: "value is not a valid email address: An email address must have an @-sign." },
      { loc: ["body", "password"], msg: "Value error, Password must contain a digit" },
      { loc: ["body", "email"], msg: "something else about the email" },
    ];
    expect(errorText(fail(422, detail), "x")).toBe(
      "Username should have at least 3 characters. Enter a valid email address. Password must contain a digit."
    );
  });

  it("prefixes a field label onto a message that does not name it", () => {
    expect(
      errorText(fail(422, [{ loc: ["body", "name"], msg: "Must not be blank" }]), "x")
    ).toBe("Name must not be blank.");
  });

  it("keeps an unknown field's message as it is", () => {
    expect(
      errorText(fail(422, [{ loc: ["body", "bio"], msg: "Too long" }]), "x")
    ).toBe("Too long.");
  });

  it("falls back by status when there is no usable detail", () => {
    expect(errorText(fail(401), "x")).toBe("Incorrect email or password.");
    expect(errorText(fail(429), "x")).toBe(
      "Too many attempts. Wait a moment and try again."
    );
    expect(errorText(fail(422, [{ loc: ["body"], msg: "" }]), "fallback")).toBe(
      "fallback"
    );
    expect(errorText(fail(403, "   "), "fallback")).toBe("fallback");
  });
});

describe("loginErrorText", () => {
  it("does not say whether the account exists", () => {
    expect(loginErrorText(fail(401, "User not found"))).toBe(
      "Incorrect email or password."
    );
    expect(loginErrorText(fail(404, "User not found"))).toBe(
      "Incorrect email or password."
    );
  });

  it("uses the general wording for anything else", () => {
    expect(loginErrorText(fail(500))).toBe(
      "The server is having trouble. Try again in a moment."
    );
    expect(loginErrorText(fail(400))).toBe("Could not sign you in. Try again.");
  });
});
