import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { authApi } from "../api/endpoints";
import { ApiError } from "../api/http";
import { AUTH_STATE_KEY } from "../utils/useAuthState";
import Button from "./Button";
import { Field, Form, FormActions } from "./Form";
import Callout from "./Callout";
import { errorMessage } from "./Banner";

function failureText(err: unknown): string {
  if (err instanceof ApiError && err.status === 429) {
    const minutes = err.retryAfterSeconds ? Math.max(1, Math.ceil(err.retryAfterSeconds / 60)) : null;
    return minutes
      ? `Too many failed logins. Try again in about ${minutes} minute${minutes === 1 ? "" : "s"}.`
      : "Too many failed logins. Try again later.";
  }
  if (err instanceof ApiError && err.status === 401) return "Wrong username or password.";
  return errorMessage(err);
}

// The username and password form of the Login page and of the dialog that
// replaces it when a session ends under an open page.
export default function LoginForm({ onSignedIn }: { onSignedIn: () => void }) {
  const queryClient = useQueryClient();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const login = useMutation({
    // The stored name is trimmed; a pasted or autofilled space would fail the login.
    mutationFn: () => authApi.login({ username: username.trim(), password }),
    onSuccess: () => {
      setPassword("");
      onSignedIn();
    },
    // 409: the login was turned off elsewhere. Reading the state again leaves
    // this form for the page that applies now.
    onError: (err) => {
      if (err instanceof ApiError && err.status === 409) queryClient.invalidateQueries({ queryKey: AUTH_STATE_KEY });
    },
  });

  return (
    <Form
      onSubmit={(e) => {
        e.preventDefault();
        login.mutate();
      }}
    >
      <Field label="Username">
        <input type="text" autoComplete="username" autoFocus value={username} onChange={(e) => setUsername(e.target.value)} />
      </Field>
      <Field label="Password">
        <input
          type="password"
          autoComplete="current-password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
        />
      </Field>
      <FormActions>
        <Button variant="primary" type="submit" disabled={login.isPending || !username.trim() || !password}>
          Sign in
        </Button>
      </FormActions>
      {login.isError && <Callout tone="danger">{failureText(login.error)}</Callout>}
    </Form>
  );
}
