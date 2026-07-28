import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { Markdown } from "./Markdown";

describe("Markdown · 统一安全 URL transform", () => {
  it("保留安全外链/站内路径，并给新窗口链接完整隔离属性", () => {
    render(<Markdown>{"[外部来源](https://source.example/a) 与 [站内证据](/decision?plan=7)"}</Markdown>);

    expect(screen.getByRole("link", { name: "外部来源" })).toHaveAttribute("href", "https://source.example/a");
    expect(screen.getByRole("link", { name: "站内证据" })).toHaveAttribute("href", "/decision?plan=7");
    for (const link of screen.getAllByRole("link")) {
      expect(link).toHaveAttribute("target", "_blank");
      expect(link).toHaveAttribute("rel", "noopener noreferrer");
    }
  });

  it("非法链接只降为普通文本，后续正文不被整包丢弃", () => {
    render(
      <Markdown>
        {"前文 [脚本链接](javascript:alert(1))、[协议相对](//evil.example/x)、[凭据链接](https://u:p@example.com/x)；后文仍在。"}
      </Markdown>,
    );

    expect(screen.queryAllByRole("link")).toHaveLength(0);
    expect(screen.getByText(/脚本链接/)).toBeInTheDocument();
    expect(screen.getByText(/协议相对/)).toBeInTheDocument();
    expect(screen.getByText(/凭据链接/)).toBeInTheDocument();
    expect(screen.getByText(/后文仍在/)).toBeInTheDocument();
  });

  it("raw HTML、script 与 event handler 继续被净化，普通正文仍在", () => {
    const { container } = render(
      <Markdown>{'<script>SCRIPT_LEAK</script>\n<a href="https://source.example/raw" onclick="EVENT_LEAK">RAW_LINK</a>\n\n普通正文仍在。'}</Markdown>,
    );

    expect(container.querySelector("script")).toBeNull();
    expect(container.querySelector("[onclick]")).toBeNull();
    expect(container.querySelector("a")).toBeNull();
    expect(screen.getByText("普通正文仍在。")).toBeInTheDocument();
  });
});
