import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import Card from "./Card";

describe("Card", () => {
  it("is a labelled section with a heading", () => {
    render(
      <Card title="Run">
        <p>body</p>
      </Card>
    );
    const section = screen.getByRole("region", { name: "Run" });
    expect(section).toHaveClass("bp-card");
    // Titled like a fieldset's legend, so every box on a page has one heading style.
    expect(screen.getByRole("heading", { level: 2, name: "Run" })).toHaveClass("bp-card__title");
    expect(section).toHaveClass("bp-card--titled");
    expect(section).toHaveTextContent("body");
  });

  it("takes a label different from its title", () => {
    render(
      <Card title="Status" label="Connector status">
        x
      </Card>
    );
    expect(screen.getByRole("region", { name: "Connector status" })).toBeInTheDocument();
  });
});
