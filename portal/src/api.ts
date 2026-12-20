// The portal API, on the portal's own origin (/api). The session is an HTTP-only
// cookie the browser sends automatically; state-changing calls also send the CSRF token.

/** The logged-in operator and this session's CSRF token. */
export type Me = {
  id: string;
  display_name: string;
  csrf_token: string;
};

export type ChannelStatus = "ok" | "bot_not_admin" | "unreachable";
// A master channel has to be private; "public" is one that has been given an @username.
export type MasterChannelStatus = ChannelStatus | "public";

/** A destination channel: a Telegram channel of the operator's where the bot publishes. */
export type Channel = {
  id: string;
  chat_id: number;
  title: string;
  username: string | null;
  status: ChannelStatus;
  last_checked_at: string;
};

export type ConnectionStatus = "active" | "expired" | "not_connected";

/** A merchant connection: status and details only; its credentials (cookies, an API key)
 * never come back. */
export type Connection = {
  merchant: string;
  name: string;
  status: ConnectionStatus;
  connected_at: string | null;
  last_verified_at: string | null;
  /** When the hourly session check last found it working. */
  last_checked_at: string | null;
  /** When it was found expired (null while active). */
  expired_at: string | null;
  last_error: string | null;
  credential_form: {
    label: string;
    instructions: string;
    /** What the operator pastes, as a sentence names it: "cookies", "API key". */
    paste: string;
    /** "text": several readable lines. "secret": one line, hidden as it is typed. */
    input: "text" | "secret";
    placeholder: string;
  };
};

export type ConnectionTest = {
  connection: Connection;
  affiliate_url: string | null;
  error: string | null;
};

/** The operator's master channel: their own private channel that drafts are posted to. */
export type MasterChannel = {
  chat_id: number;
  title: string;
  username: string | null;
  status: MasterChannelStatus;
  last_checked_at: string;
};

/** The master channel (null: none set), and how many drafts are held because the bot
 * has no master channel it can post in. */
export type MasterChannelView = { master_channel: MasterChannel | null; held_drafts: number };

/** The operator's listener connection: their Telegram account that reads source channels.
 * Status and account only; the session never comes back. */
export type Listener = {
  status: ConnectionStatus;
  account: { telegram_user_id: number; name: string; username: string | null } | null;
  connected_at: string | null;
  /** When the listener last received a post from a listened channel. */
  last_post_at: string | null;
  expired_at: string | null;
  last_error: string | null;
  /** A login in progress: Telegram sent a code, or asked for the 2FA password. */
  login: { step: "code" | "password"; phone: string; expires_at: string } | null;
};

export type ApprovalMode = "manual" | "auto_when_clean";

export type PublishingSettings = {
  manual_forward_approval_mode: ApprovalMode;
  /** Catch-up after downtime picks up missed posts at most this many minutes old. */
  catch_up_minutes: number;
  /** At most this many drafts auto-published per rolling hour; null for no limit. */
  auto_publish_limit: number | null;
  /** A listened post with the same products as one from the last N hours waits for
   * review (a Duplicate); null switches the check off. */
  duplicate_window_hours: number | null;
};

/** A channel or group the listener account is in (or was, when `joined` is false). */
export type ListenedChannel = {
  chat_id: number;
  title: string;
  username: string | null;
  kind: "channel" | "group";
  joined: boolean;
  /** owner: the account created the chat; guest: any other member, admins included.
   * null when not joined: Telegram doesn't say. */
  role: "owner" | "guest" | null;
  listening: boolean;
  approval_mode: ApprovalMode;
  /** A Protected channel: its owner has "Restrict saving content" on, so its posts can't
   * be forwarded. They are picked up only while `copy_protected` is on. */
  protected: boolean;
  /** The operator's "Copy protected posts" choice for this channel. */
  copy_protected: boolean;
};

/** What the operator changes on a listened channel. */
export type ListenedChannelChanges = {
  listening?: boolean;
  approval_mode?: ApprovalMode;
  copy_protected?: boolean;
};

export type TelegramLoginData = Record<string, string | number>;

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(path, { credentials: "same-origin", ...init });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new ApiError(response.status, body.detail ?? response.statusText);
  }
  return (response.status === 204 ? undefined : await response.json()) as T;
}

export const api = {
  config: () =>
    request<{ telegram_bot_username: string; telegram_bot_id: number }>("/api/auth/config"),

  me: () => request<Me>("/api/me"),

  /** Ask the system owner to allowlist this Telegram ID (no login needed). */
  requestAccess: (telegramId: number) =>
    request<void>("/api/access-requests", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ telegram_id: telegramId }),
    }),

  logIn: (data: TelegramLoginData) =>
    request<Me>("/api/auth/telegram", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data),
    }),

  logOut: (csrfToken: string) =>
    request<void>("/api/auth/logout", {
      method: "POST",
      headers: { "X-CSRF-Token": csrfToken },
    }),

  channels: () => request<Channel[]>("/api/channels"),

  /** `channel` is an @username or chat ID, as the operator typed it. */
  registerChannel: (csrfToken: string, channel: string) =>
    request<Channel>("/api/channels", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrfToken },
      body: JSON.stringify({ channel }),
    }),

  reverifyChannel: (csrfToken: string, id: string) =>
    request<Channel>(`/api/channels/${encodeURIComponent(id)}/verify`, {
      method: "POST",
      headers: { "X-CSRF-Token": csrfToken },
    }),

  removeChannel: (csrfToken: string, id: string) =>
    request<void>(`/api/channels/${encodeURIComponent(id)}`, {
      method: "DELETE",
      headers: { "X-CSRF-Token": csrfToken },
    }),

  connection: (merchant: string) =>
    request<Connection>(`/api/connections/${encodeURIComponent(merchant)}`),

  /** `credentials`: what the merchant's credential form asks for, as pasted. */
  saveConnection: (csrfToken: string, merchant: string, credentials: string) =>
    request<Connection>(`/api/connections/${encodeURIComponent(merchant)}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrfToken },
      body: JSON.stringify({ credentials }),
    }),

  testConnection: (csrfToken: string, merchant: string) =>
    request<ConnectionTest>(`/api/connections/${encodeURIComponent(merchant)}/test`, {
      method: "POST",
      headers: { "X-CSRF-Token": csrfToken },
    }),

  listener: () => request<Listener>("/api/listener"),

  /** A listener login step: the phone number, the code Telegram sent, or the 2FA password. */
  listenerStep: (
    csrfToken: string,
    step: "login" | "login/code" | "login/password",
    body: { phone: string } | { code: string } | { password: string },
  ) =>
    request<Listener>(`/api/listener/${step}`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrfToken },
      body: JSON.stringify(body),
    }),

  cancelListenerLogin: (csrfToken: string) =>
    request<void>("/api/listener/login", {
      method: "DELETE",
      headers: { "X-CSRF-Token": csrfToken },
    }),

  /** Read live from Telegram each time: the refresh after joining a channel. */
  masterChannel: () => request<MasterChannelView>("/api/master-channel"),

  setMasterChannel: (csrfToken: string, channel: string) =>
    request<MasterChannelView>("/api/master-channel", {
      method: "PUT",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrfToken },
      body: JSON.stringify({ channel }),
    }),

  reverifyMasterChannel: (csrfToken: string) =>
    request<MasterChannelView>("/api/master-channel/verify", {
      method: "POST",
      headers: { "X-CSRF-Token": csrfToken },
    }),

  removeMasterChannel: (csrfToken: string) =>
    request<void>("/api/master-channel", {
      method: "DELETE",
      headers: { "X-CSRF-Token": csrfToken },
    }),

  /** `copy_available`: whether "Copy protected posts" can be switched on at all (the
   * system owner's setting). */
  listenedChannels: () =>
    request<{ channels: ListenedChannel[]; copy_available: boolean }>("/api/listener/channels"),

  updateListenedChannel: (csrfToken: string, chatId: number, changes: ListenedChannelChanges) =>
    request<ListenedChannel>(`/api/listener/channels/${chatId}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrfToken },
      body: JSON.stringify(changes),
    }),

  publishingSettings: () => request<PublishingSettings>("/api/publishing-settings"),

  updatePublishingSettings: (csrfToken: string, changes: Partial<PublishingSettings>) =>
    request<PublishingSettings>("/api/publishing-settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrfToken },
      body: JSON.stringify(changes),
    }),

  disconnectListener: (csrfToken: string) =>
    request<void>("/api/listener", {
      method: "DELETE",
      headers: { "X-CSRF-Token": csrfToken },
    }),

  disconnect: (csrfToken: string, merchant: string) =>
    request<void>(`/api/connections/${encodeURIComponent(merchant)}`, {
      method: "DELETE",
      headers: { "X-CSRF-Token": csrfToken },
    }),
};
