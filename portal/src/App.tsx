import { type ReactNode, useCallback, useEffect, useState } from "react";
import { ApiError, api, type Me, type TelegramLoginData } from "./api";
import { Channels } from "./Channels";
import { MerchantConnection } from "./MerchantConnection";
import { ListenerConnection } from "./ListenerConnection";
import { MasterChannel } from "./MasterChannel";
import { PublishingSettings } from "./PublishingSettings";
import { RequestAccess } from "./RequestAccess";
import { TelegramLoginButton } from "./TelegramLoginButton";
import { ThemeToggle } from "./theme";
import { Alert, Button, Icon, Spinner, StepNumber } from "./ui";

type State =
  | { kind: "loading" }
  | { kind: "logged-out"; botId: number; error?: string }
  | { kind: "logged-in"; me: Me; error?: string };

function loginError(error: unknown): string {
  if (error instanceof ApiError && error.status === 403) {
    return "This Telegram account isn't allowed to use the portal yet. Request access first, then log in again once the owner approves it.";
  }
  if (error instanceof ApiError && error.status === 401) {
    return "The Telegram login couldn't be verified. Please try again.";
  }
  return "Something went wrong. Please try again.";
}

export function App() {
  const [state, setState] = useState<State>({ kind: "loading" });

  const showLogin = useCallback(async (error?: string) => {
    const { telegram_bot_id } = await api.config();
    setState({ kind: "logged-out", botId: telegram_bot_id, error });
  }, []);

  useEffect(() => {
    api
      .me()
      .then((me) => setState({ kind: "logged-in", me }))
      .catch(() => showLogin());
  }, [showLogin]);

  const onAuth = useCallback(
    (data: TelegramLoginData) => {
      api
        .logIn(data)
        .then((me) => setState({ kind: "logged-in", me }))
        .catch((error) => showLogin(loginError(error)));
    },
    [showLogin],
  );

  const logOut = async (me: Me) => {
    try {
      await api.logOut(me.csrf_token);
    } catch {
      // Still logged in: say so rather than pretending the logout worked.
      setState({ kind: "logged-in", me, error: "Logging out failed. Please try again." });
      return;
    }
    await showLogin();
  };

  if (state.kind === "loading") {
    return (
      <div className="flex min-h-screen items-center justify-center gap-3 text-sm text-fg-muted">
        <Spinner className="size-5 text-brand-600" />
        Loading portal…
      </div>
    );
  }

  if (state.kind === "logged-out") {
    return <LoginScreen botId={state.botId} error={state.error} onAuth={onAuth} />;
  }

  return (
    <div className="relative min-h-screen">
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-x-0 top-0 h-72 bg-[radial-gradient(ellipse_at_top,rgba(99,102,241,0.12),transparent_70%)] dark:bg-[radial-gradient(ellipse_at_top,rgba(99,102,241,0.16),transparent_70%)]"
      />
      <TopBar me={state.me} onLogOut={() => logOut(state.me)} />
      <main className="relative mx-auto max-w-5xl space-y-4 px-4 py-5 sm:px-6 sm:py-6">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-fg">Settings</h1>
          <p className="mt-0.5 text-sm text-fg-muted">
            Logged in as <span className="font-medium text-fg">{state.me.display_name}</span>.
            Connect your Daraz and Cartup affiliate accounts, choose where the bot publishes, and connect the Telegram account that listens to source channels.
          </p>
        </div>
        {state.error && <Alert tone="error">{state.error}</Alert>}
        <MerchantConnection csrfToken={state.me.csrf_token} merchant="daraz" name="Daraz" />
        <MerchantConnection csrfToken={state.me.csrf_token} merchant="cartup" name="Cartup" />
        <MasterChannel csrfToken={state.me.csrf_token} />
        <Channels csrfToken={state.me.csrf_token} />
        <ListenerConnection csrfToken={state.me.csrf_token} />
        <PublishingSettings csrfToken={state.me.csrf_token} />
      </main>
    </div>
  );
}

function Brand({ inverted = false }: { inverted?: boolean }) {
  return (
    <div className="flex items-center gap-2.5">
      <div
        className={`flex size-8 items-center justify-center rounded-lg ${inverted ? "bg-white/15 text-white ring-1 ring-white/20" : "bg-brand-600 text-white"}`}
      >
        <Icon.Logo className="size-4.5" />
      </div>
      <span className={`text-sm font-semibold tracking-tight ${inverted ? "text-white" : "text-fg"}`}>
        Affiliate Portal
      </span>
    </div>
  );
}

function initials(name: string): string {
  return (
    name
      .split(/\s+/)
      .filter(Boolean)
      .slice(0, 2)
      .map((part) => part[0]?.toUpperCase())
      .join("") || "?"
  );
}

/** The logged-in header: brand, who is logged in, and Log out. */
function TopBar({ me, onLogOut }: { me: Me; onLogOut: () => void }) {
  return (
    <header className="sticky top-0 z-10 border-b border-line bg-surface/80 backdrop-blur">
      <div className="mx-auto flex h-14 max-w-5xl items-center justify-between gap-4 px-4 sm:px-6">
        <Brand />
        <div className="flex items-center gap-3">
          <div className="flex items-center gap-2.5">
            <div
              aria-hidden="true"
              className="flex size-8 items-center justify-center rounded-full bg-brand-100 text-xs font-semibold text-brand-700 dark:bg-brand-500/15 dark:text-brand-300"
            >
              {initials(me.display_name)}
            </div>
            <span className="hidden text-sm font-medium text-fg-soft sm:block">{me.display_name}</span>
          </div>
          <ThemeToggle />
          <div className="h-6 w-px bg-line" />
          <Button variant="ghost" size="sm" icon={<Icon.LogOut />} onClick={onLogOut}>
            Log out
          </Button>
        </div>
      </div>
    </header>
  );
}

function Feature({ icon, title, children }: { icon: ReactNode; title: string; children: ReactNode }) {
  return (
    <li className="flex gap-4">
      <div className="flex size-10 shrink-0 items-center justify-center rounded-lg bg-white/10 text-white ring-1 ring-white/15">
        {icon}
      </div>
      <div>
        <p className="font-medium text-white">{title}</p>
        <p className="mt-1 text-sm leading-relaxed text-brand-100/80">{children}</p>
      </div>
    </li>
  );
}

function StepHeading({ n, title, children }: { n: number; title: string; children?: ReactNode }) {
  return (
    <div className="flex gap-3">
      <StepNumber n={n} />
      <div>
        <h2 className="text-sm font-semibold text-fg">{title}</h2>
        {children && <p className="mt-0.5 text-sm text-fg-muted">{children}</p>}
      </div>
    </div>
  );
}

/** Logged out: a brand panel (wide screens only), then log in, then request access. */
function LoginScreen({
  botId,
  error,
  onAuth,
}: {
  botId: number;
  error?: string;
  onAuth: (data: TelegramLoginData) => void;
}) {
  return (
    <div className="grid min-h-screen lg:grid-cols-[minmax(0,5fr)_minmax(0,6fr)]">
      <aside className="relative hidden overflow-hidden bg-brand-900 lg:flex lg:flex-col lg:justify-between lg:p-12">
        <div
          aria-hidden="true"
          className="pointer-events-none absolute inset-0 bg-[radial-gradient(ellipse_at_top_left,rgba(99,102,241,0.55),transparent_60%),radial-gradient(ellipse_at_bottom_right,rgba(79,70,229,0.35),transparent_55%)]"
        />
        <div className="relative">
          <Brand inverted />
        </div>
        <div className="relative max-w-md">
          <h2 className="text-3xl font-semibold leading-tight tracking-tight text-white">
            Turn product links into affiliate posts, automatically.
          </h2>
          <ul className="mt-10 space-y-6">
            <Feature icon={<Icon.Link className="size-5" />} title="Real affiliate links">
              Links are converted through your own Daraz and Cartup affiliate accounts.
            </Feature>
            <Feature icon={<Icon.Megaphone className="size-5" />} title="Publish to your channels">
              The bot posts straight to the Telegram channels you register.
            </Feature>
            <Feature icon={<Icon.Shield className="size-5" />} title="Private by design">
              Your cookies are stored encrypted and are never shown again.
            </Feature>
          </ul>
        </div>
        <p className="relative text-xs text-brand-100/60">Access is approved by the system owner.</p>
      </aside>

      <main className="relative flex items-center justify-center px-4 py-16 sm:px-8">
        <div className="absolute top-4 right-4">
          <ThemeToggle />
        </div>
        <div className="w-full max-w-md">
          <div className="lg:hidden">
            <Brand />
          </div>
          <h1 className="mt-8 text-2xl font-semibold tracking-tight text-fg lg:mt-0">
            Sign in to your portal
          </h1>
          <p className="mt-2 text-sm text-fg-muted">
            Use the Telegram account you use with the bot.
          </p>

          <div className="mt-8 space-y-8">
            <div className="space-y-4">
              <StepHeading n={1} title="Log in with Telegram">
                Already approved? Continue with Telegram.
              </StepHeading>
              {error && <Alert tone="error">{error}</Alert>}
              {botId ? (
                <TelegramLoginButton botId={botId} onAuth={onAuth} />
              ) : (
                <Alert tone="error">The portal is missing its bot configuration.</Alert>
              )}
            </div>

            <hr className="border-line" />

            <RequestAccess />
          </div>
        </div>
      </main>
    </div>
  );
}
