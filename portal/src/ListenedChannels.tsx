import { useCallback, useEffect, useState } from "react";
import { ApiError, api, type ApprovalMode, type ListenedChannel, type ListenedChannelChanges } from "./api";
import { Alert, Badge, Button, Icon, LoadingRow } from "./ui";

function errorMessage(error: unknown): string {
  if (error instanceof ApiError && [404, 409, 422, 502, 503].includes(error.status)) {
    return error.message;
  }
  // The proxy in front of the backend gave up waiting (the list is read from Telegram).
  if (error instanceof ApiError && error.status === 504) {
    return "Telegram took too long to answer. Please try again.";
  }
  return "Something went wrong. Please try again.";
}

/** An on/off switch. */
function Switch({
  checked,
  label,
  disabled,
  onChange,
}: {
  checked: boolean;
  label: string;
  disabled?: boolean;
  onChange: (on: boolean) => void;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      disabled={disabled}
      onClick={() => onChange(!checked)}
      className={`relative inline-flex h-6 w-11 shrink-0 cursor-pointer items-center rounded-full transition-colors disabled:cursor-not-allowed disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand-500 ${checked ? "bg-brand-600" : "bg-line-strong"}`}
    >
      <span
        aria-hidden="true"
        className={`inline-block size-5 rounded-full bg-white shadow-xs transition-transform ${checked ? "translate-x-5.5" : "translate-x-0.5"}`}
      />
    </button>
  );
}

/** The channels and groups the listener account is in: switch listening on per channel,
 * and choose its approval mode. Everything starts off. Own destination channels are left
 * out by the server. A protected channel (its owner restricted saving content) is marked,
 * and is picked up only with its own "Copy protected posts" switch on. `onListenerChanged`: the connection may have stopped working (the
 * card then offers Reconnect). */
export function ListenedChannels({
  csrfToken,
  onListenerChanged,
}: {
  csrfToken: string;
  onListenerChanged: () => void;
}) {
  const [channels, setChannels] = useState<ListenedChannel[] | null>(null);
  const [copyAvailable, setCopyAvailable] = useState(true);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    setLoading(true);
    setError(null);
    api
      .listenedChannels()
      .then(({ channels, copy_available }) => {
        setChannels(channels);
        setCopyAvailable(copy_available);
      })
      .catch((e) => {
        setError(errorMessage(e));
        if (e instanceof ApiError && e.status === 409) onListenerChanged();
      })
      .finally(() => setLoading(false));
  }, [onListenerChanged]);

  useEffect(load, [load]);

  const update = async (channel: ListenedChannel, changes: ListenedChannelChanges) => {
    setBusy(channel.chat_id);
    setError(null);
    try {
      const updated = await api.updateListenedChannel(csrfToken, channel.chat_id, changes);
      setChannels((all) => all?.map((c) => (c.chat_id === updated.chat_id ? updated : c)) ?? null);
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setBusy(null);
    }
  };

  const listening = channels?.filter((c) => c.listening).length ?? 0;

  return (
    <div className="border-t border-line">
      <div className="flex flex-wrap items-center justify-between gap-2 px-5 py-3">
        <div>
          <h3 className="text-sm font-semibold text-fg">Listened channels</h3>
          <p className="mt-0.5 text-sm text-fg-muted">
            {channels === null
              ? "The channels and groups this account is in."
              : `Listening to ${listening} of ${channels.length}. Joined a new one in Telegram? Refresh.`}
          </p>
        </div>
        <Button variant="secondary" size="sm" icon={<Icon.Refresh className="size-3.5" />} onClick={load} loading={loading} disabled={busy !== null}>
          Refresh
        </Button>
      </div>

      {error && (
        <div className="px-5 pb-3">
          <Alert tone="error">{error}</Alert>
        </div>
      )}

      {channels === null ? (
        loading && <LoadingRow label="Reading this account's channels from Telegram…" />
      ) : channels.length === 0 ? (
        <p className="border-t border-line px-5 py-6 text-center text-sm text-fg-muted">
          This account isn't in any channels or groups yet. Join your source channels in Telegram,
          then refresh.
        </p>
      ) : (
        <ul className="divide-y divide-line border-t border-line">
          {channels.map((channel) => (
            <li key={channel.chat_id} className="flex flex-wrap items-center gap-x-3.5 gap-y-2 px-5 py-3">
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  <p className="truncate text-sm font-medium text-fg">{channel.title}</p>
                  {channel.role === "owner" && (
                    <Badge tone="brand" title="You created this channel">
                      Owner
                    </Badge>
                  )}
                  {channel.role === "guest" && (
                    <Badge tone="gold" title="You're a member or admin, not the creator">
                      Guest
                    </Badge>
                  )}
                  {channel.kind === "group" && <Badge tone="neutral">Group</Badge>}
                  {!channel.joined && <Badge tone="warning">Not joined</Badge>}
                  {channel.protected && (
                    <Badge tone="warning" title="Its owner has “Restrict saving content” on: its posts can't be forwarded">
                      Protected
                    </Badge>
                  )}
                </div>
                <p className="mt-0.5 truncate font-mono text-xs text-fg-muted">
                  {channel.username ? `@${channel.username}` : channel.chat_id}
                </p>
              </div>
              <select
                aria-label={`Approval mode for ${channel.title}`}
                value={channel.approval_mode}
                disabled={busy !== null}
                onChange={(e) => update(channel, { approval_mode: e.target.value as ApprovalMode })}
                className="h-8 rounded-lg border-0 bg-surface px-2 text-sm text-fg ring-1 ring-inset ring-line-strong disabled:opacity-50"
              >
                <option value="manual">Manual</option>
                <option value="auto_when_clean">Auto-publish when clean</option>
              </select>
              <Switch
                checked={channel.listening}
                label={`Listen to ${channel.title}`}
                disabled={busy !== null || (!channel.joined && !channel.listening)}
                onChange={(on) => update(channel, { listening: on })}
              />
              {channel.protected && (
                <div className="flex basis-full items-start gap-3 rounded-lg bg-surface-muted px-3 py-2.5">
                  {copyAvailable ? (
                    <>
                      <div className="min-w-0 flex-1">
                        <p className="text-sm font-medium text-fg">Copy protected posts</p>
                        <p className="mt-0.5 text-sm text-fg-muted">
                          {channel.copy_protected
                            ? "Posts are copied to the bot, not forwarded."
                            : "Off: nothing is picked up from this channel."}{" "}
                          Its owner has restricted saving and forwarding. Copying goes against
                          that choice and puts your listener account at more risk, so use a spare
                          account. A post with a file over 50 MB is skipped.
                        </p>
                      </div>
                      <Switch
                        checked={channel.copy_protected}
                        label={`Copy protected posts from ${channel.title}`}
                        disabled={busy !== null}
                        onChange={(on) => update(channel, { copy_protected: on })}
                      />
                    </>
                  ) : (
                    <p className="text-sm text-fg-muted">
                      Its owner has restricted saving and forwarding, so nothing is picked up from
                      this channel. Copying protected posts is not available on this system.
                    </p>
                  )}
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
