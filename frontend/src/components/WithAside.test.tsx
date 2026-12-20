import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import WithAside from "./WithAside";
import { gridOf, inAside, inMain } from "../testing/layout";

describe("WithAside", () => {
  it("puts the main content first and the card after it", () => {
    const { container } = render(
      <WithAside aside={<p>Card</p>}>
        <p>Form</p>
      </WithAside>
    );
    const form = screen.getByText("Form");
    const card = screen.getByText("Card");
    expect(inMain(form)).toBe(true);
    expect(inAside(card)).toBe(true);
    expect(inAside(form)).toBe(false);
    expect(gridOf(form)).toBe(gridOf(card));
    const grid = container.querySelector(".bp-with-aside");
    expect(grid?.children[0]).toHaveClass("bp-with-aside__main");
    expect(grid?.children[1]).toHaveClass("bp-with-aside__aside");
  });

  it("renders no grid without a card", () => {
    const { container } = render(
      <WithAside aside={null}>
        <p>Form</p>
      </WithAside>
    );
    expect(screen.getByText("Form")).toBeInTheDocument();
    expect(container.querySelector(".bp-with-aside")).toBeNull();
    const none = render(<WithAside aside={false}>x</WithAside>);
    expect(none.container.querySelector(".bp-with-aside")).toBeNull();
  });

  it("keeps main mounted when the card comes or goes", () => {
    const { rerender } = render(
      <WithAside aside={null}>
        <input aria-label="Address" />
      </WithAside>
    );
    const before = screen.getByLabelText("Address");
    rerender(
      <WithAside aside={<p>Card</p>}>
        <input aria-label="Address" />
      </WithAside>
    );
    expect(screen.getByLabelText("Address")).toBe(before);
    rerender(
      <WithAside aside={null}>
        <input aria-label="Address" />
      </WithAside>
    );
    expect(screen.getByLabelText("Address")).toBe(before);
  });

  it("is not a landmark of its own", () => {
    render(
      <WithAside aside={<p>Card</p>}>
        <p>Form</p>
      </WithAside>
    );
    expect(screen.queryByRole("complementary")).toBeNull();
  });
});
