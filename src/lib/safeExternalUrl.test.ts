import { describe, expect, it } from "vitest";
import { safeExternalUrl } from "./safeExternalUrl";

const ORIGIN = "https://terminal.example";

describe("safeExternalUrl", () => {
  it.each([
    ["https://news.example/a?x=1#proof", "https://news.example/a?x=1#proof"],
    ["http://news.example/a", "http://news.example/a"],
    ["  https://news.example/a  ", "https://news.example/a"],
    ["/market?tab=news#latest", "/market?tab=news#latest"],
    ["/", "/"],
  ])("允许无凭据 HTTP(S) 与单斜杠同源路径: %s", (input, expected) => {
    expect(safeExternalUrl(input, ORIGIN)).toBe(expected);
  });

  it.each([
    null,
    undefined,
    "",
    "   ",
    "news.example/a",
    "//news.example/a",
    "///news.example/a",
    "javascript:alert(1)",
    "data:text/html,boom",
    "file:///etc/passwd",
    "blob:https://terminal.example/id",
    "ftp://news.example/a",
    "https://user@news.example/a",
    "https://user:secret@news.example/a",
    "https:\\news.example\\a",
    "/safe\\evil",
    "https://news.example/a\nnext",
    "\u0000https://news.example/a",
    `https://news.example/${"x".repeat(2049)}`,
  ])("拒绝坏形、危险协议、凭据、控制字符、反斜杠与超长 URL: %s", (input) => {
    expect(safeExternalUrl(input, ORIGIN)).toBeNull();
  });

  it("current origin 非 HTTP(S) 或损坏时拒绝站内路径", () => {
    expect(safeExternalUrl("/market", "file:///tmp/index.html")).toBeNull();
    expect(safeExternalUrl("/market", "not-an-origin")).toBeNull();
  });
});
