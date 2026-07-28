import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { Button } from "@/components/ui/Button";
import { Dialog } from "@/components/ui/Dialog";
import { Card } from "./Card";

describe("Card elevation semantics", () => {
  it.each([
    [undefined, "shadow-elev-1"],
    [0, "shadow-elev-0"],
    [2, "shadow-elev-2"],
  ] as const)("maps elev=%s to its semantic shadow", (elev, expected) => {
    render(<Card elev={elev}>surface</Card>);
    expect(screen.getByText("surface").closest("section")).toHaveClass(expected);
  });

  it("keeps sunken surfaces shadow-free and buttons on semantic interaction surfaces", () => {
    render(
      <>
        <Card tone="sunken" elev={2}>sunken</Card>
        <Button>action</Button>
      </>,
    );
    expect(screen.getByText("sunken").closest("section")).toHaveClass("shadow-elev-0");
    expect(screen.getByRole("button", { name: "action" })).toHaveClass("hover:bg-sunken", "active:bg-sunken");
  });

  it("uses elev-2 for shared dialogs without losing Radix description", () => {
    render(<Dialog open onOpenChange={() => {}} title="确认">body</Dialog>);
    const dialog = screen.getByRole("dialog", { name: "确认" });
    expect(dialog).toHaveClass("shadow-elev-2");
    expect(dialog).toHaveAccessibleDescription("对话框操作");
  });
});
