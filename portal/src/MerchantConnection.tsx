import { type FormEvent, useCallback, useEffect, useState } from "react";
import { ApiError, api, type Connection, type ConnectionStatus } from "./api";
import {
  Alert,
  Badge,
  Button,
  Card,
  CardHeader,
  ConfirmButton,
  Icon,
  Input,
  LoadingRow,
  Textarea,
  type Tone,
  formatDate,
} from "./ui";

const STATUS_BADGE: Record<ConnectionStatus, { label: string; tone: Tone }> = {
  active: { label: "Active", tone: "success" },
  expired: { label: "Expired", tone: "warning" },
  not_connected: { label: "Not connected", tone: "neutral" },
};

function errorMessage(error: unknown): string {
  // The API's refusals (409, 422, 503) carry a reason written for the operator.
  if (error instanceof ApiError && [409, 422, 503].includes(error.status)) {
    return error.message;
  }
  return "Something went wrong. Please try again.";
}

function Fact({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className="text-xs font-medium text-fg-muted">{label}</dt>
      <dd className="mt-0.5 text-sm font-medium text-fg">{value}</dd>
    </div>
  );
}

function capitalised(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** One merchant's connection: paste what its credential form asks for (Daraz's dashboard
 * cookies, Cartup's API key), see the status, test, disconnect and wipe. What is pasted is
 * sent once and never shown again: the API doesn't return it. `name` titles the card
 * until the connection has loaded. */
export function MerchantConnection({
  csrfToken,
  merchant,
  name,
}: {
  csrfToken: string;
  merchant: string;
  name: string;
}) {
  const [connection, setConnection] = useState<Connection | null>(null);
  const [pasted, setPasted] = useState("");
  const [busy, setBusy] = useState<"save" | "test" | "disconnect" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tested, setTested] = useState<{ url: string | null; error: string | null } | null>(null);

  const load = useCallback(() => {
    api
      .connection(merchant)
      .then(setConnection)
      .catch((e) => setError(errorMessage(e)));
  }, [merchant]);

  useEffect(load, [load]);

  const run = async (key: "save" | "test" | "disconnect", action: () => Promise<void>) => {
    setBusy(key);
    setError(null);
    setTested(null);
    try {
      await action();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(null);
    }
  };

  const save = (event: FormEvent) => {
    event.preventDefault();
    if (!pasted.trim()) return;
    run("save", async () => {
      setConnection(await api.saveConnection(csrfToken, merchant, pasted));
      setPasted("");
    });
  };

  const test = () =>
    run("test", async () => {
      const result = await api.testConnection(csrfToken, merchant);
      setConnection(result.connection);
      setTested({ url: result.affiliate_url, error: result.error });
    });

  const disconnect = () =>
    run("disconnect", async () => {
      await api.disconnect(csrfToken, merchant);
      load();
    });

  const connected = connection !== null && connection.status !== "not_connected";
  const form = connection?.credential_form;
  const fieldId = `${merchant}-credentials`;

  return (
    <Card>
      <CardHeader
        icon={<Icon.Link className="size-5" />}
        title={`${name} connection`}
        description={`${name} links are converted with your own ${name} affiliate account.`}
        aside={connection && <Badge tone={STATUS_BADGE[connection.status].tone}>{STATUS_BADGE[connection.status].label}</Badge>}
      />

      {connection === null || !form ? (
        error ? (
          <div className="px-5 py-4">
            <Alert tone="error">{error}</Alert>
          </div>
        ) : (
          <LoadingRow label="Loading connection…" />
        )
      ) : (
        <div className="space-y-4 px-5 py-4">
          {connected && (
            <dl className="grid grid-cols-1 gap-3 rounded-lg bg-surface-muted px-4 py-3 ring-1 ring-inset ring-line sm:grid-cols-3">
              <Fact label={`${capitalised(form.paste)} saved`} value={formatDate(connection.connected_at)} />
              <Fact label="Last verified" value={formatDate(connection.last_verified_at)} />
              <Fact label="Last checked" value={formatDate(connection.last_checked_at)} />
            </dl>
          )}

          {/* When it expired, last_error holds the same reason: one alert, not two. */}
          {connection.expired_at ? (
            <Alert tone="warning" title={`Found expired ${formatDate(connection.expired_at)}`}>
              {connection.last_error && <p>{connection.last_error}</p>}
              <p>Reconnect below.</p>
            </Alert>
          ) : (
            connection.last_error && (
              <Alert tone="warning" title="Last error">
                {connection.last_error}
              </Alert>
            )
          )}

          <form onSubmit={save} className="space-y-3">
            <div>
              <label htmlFor={fieldId} className="flex items-center gap-2 text-sm font-medium text-fg">
                {form.input === "secret" ? (
                  <Icon.Shield className="text-fg-muted" />
                ) : (
                  <Icon.Cookie className="text-fg-muted" />
                )}
                {form.label}
              </label>
              <p className="mt-0.5 text-sm leading-relaxed text-fg-muted">{form.instructions}</p>
            </div>
            {form.input === "secret" ? (
              <Input
                id={fieldId}
                type="password"
                value={pasted}
                onChange={(e) => setPasted(e.target.value)}
                placeholder={form.placeholder}
                spellCheck={false}
                autoComplete="off"
                className="font-mono text-xs"
              />
            ) : (
              <Textarea
                id={fieldId}
                value={pasted}
                onChange={(e) => setPasted(e.target.value)}
                placeholder={form.placeholder}
                rows={4}
                spellCheck={false}
                autoComplete="off"
                className="font-mono text-xs"
              />
            )}
            <p className="flex items-center gap-1.5 text-xs text-fg-muted">
              <Icon.Shield className="size-3.5" />
              Stored encrypted, and never shown again.
            </p>

            <div className="flex flex-wrap items-center gap-2 border-t border-line pt-3">
              <Button type="submit" loading={busy === "save"} disabled={busy !== null || !pasted.trim()}>
                {busy === "save" ? "Saving…" : `${connected ? "Replace" : "Save"} ${form.paste}`}
              </Button>
              {connected && (
                <>
                  <Button
                    variant="secondary"
                    icon={<Icon.Zap />}
                    onClick={test}
                    loading={busy === "test"}
                    disabled={busy !== null}
                  >
                    {busy === "test" ? "Testing…" : "Test connection"}
                  </Button>
                  <div className="ml-auto">
                    <ConfirmButton
                      label="Disconnect & wipe"
                      question={`Wipe the saved ${form.paste}?`}
                      confirmLabel="Disconnect & wipe"
                      icon={<Icon.Trash />}
                      onConfirm={disconnect}
                      loading={busy === "disconnect"}
                      disabled={busy !== null}
                    />
                  </div>
                </>
              )}
            </div>
          </form>

          {tested?.url && (
            <Alert tone="success" title="It works">
              {connection.name} made this affiliate link:{" "}
              <a
                href={tested.url}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1 break-all font-medium underline underline-offset-2"
              >
                {tested.url}
                <Icon.External className="size-3.5" />
              </a>
            </Alert>
          )}
          {tested?.error && <Alert tone="warning">{tested.error}</Alert>}
          {error && <Alert tone="error">{error}</Alert>}
        </div>
      )}
    </Card>
  );
}
