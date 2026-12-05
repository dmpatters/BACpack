import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import LoginForm from "./LoginForm";
import { authApi } from "../api/endpoints";
import { ApiError } from "../api/http";
import { AUTH_STATE_KEY } from "../utils/useAuthState";
import { expectNamedControls } from "../testing/controls";

vi.mock("../api/endpoints", () => ({
  authApi: { login: vi.fn() },
}));

async function signIn(username = "owner") {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const invalidate = vi.spyOn(client, "invalidateQueries");
  render(
    <QueryClientProvider client={client}>
      <LoginForm onSignedIn={() => {}} />
    </QueryClientProvider>
  );
  const user = userEvent.setup();
  await user.type(screen.getByLabelText("Username"), username);
  await user.type(screen.getByLabelText("Password"), "a long enough password");
  await user.click(screen.getByRole("button", { name: "Sign in" }));
  return invalidate;
}

describe("LoginForm", () => {
  beforeEach(() => vi.clearAllMocks());

  it("reads the auth state again when the login was turned off elsewhere (409)", async () => {
    vi.mocked(authApi.login).mockRejectedValue(new ApiError("login is not turned on", 409));
    const invalidate = await signIn();
    expect(await screen.findByText("login is not turned on")).toBeInTheDocument();
    expect(invalidate).toHaveBeenCalledWith({ queryKey: AUTH_STATE_KEY });
  });

  it("names every control", () => {
    const client = new QueryClient();
    const { container } = render(
      <QueryClientProvider client={client}>
        <LoginForm onSignedIn={() => {}} />
      </QueryClientProvider>
    );
    expect(container.querySelector('input[type="password"]')).not.toBeNull();
    expectNamedControls(container);
  });

  it("signs in with the username trimmed, as it is stored", async () => {
    vi.mocked(authApi.login).mockResolvedValue({} as never);
    await signIn(" owner ");
    expect(authApi.login).toHaveBeenCalledWith({ username: "owner", password: "a long enough password" });
  });

  it("a wrong password stays on the form", async () => {
    vi.mocked(authApi.login).mockRejectedValue(new ApiError("wrong username or password", 401));
    const invalidate = await signIn();
    expect(await screen.findByText("Wrong username or password.")).toBeInTheDocument();
    expect(invalidate).not.toHaveBeenCalled();
  });
});
