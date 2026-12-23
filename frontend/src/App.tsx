import { lazy, Suspense } from "react";
import { BrowserRouter, Navigate, Routes, Route } from "react-router-dom";
import AuthPage from "./auth/AuthPage";
import RequireAuth from "./auth/RequireAuth";
import { AuthProvider } from "./auth/AuthContext";
import LandingPage from "./landing_page/LandingPage";
import InvitePage from "./guild/InvitePage";

// One dynamic import shared by every signed-in route, so they resolve to a
// single chunk that loads once.
const signedIn = () => import("./signedIn");
const MainLayout = lazy(() => signedIn().then((m) => ({ default: m.MainLayout })));
const MessageLayout = lazy(() => signedIn().then((m) => ({ default: m.MessageLayout })));
const DMView = lazy(() => signedIn().then((m) => ({ default: m.DMView })));
const GuildLayout = lazy(() => signedIn().then((m) => ({ default: m.GuildLayout })));
const GuildsHome = lazy(() => signedIn().then((m) => ({ default: m.GuildsHome })));
const GuildChannelView = lazy(() => signedIn().then((m) => ({ default: m.GuildChannelView })));
const GuildIndex = lazy(() => signedIn().then((m) => ({ default: m.GuildIndex })));
const HomePage = lazy(() => signedIn().then((m) => ({ default: m.HomePage })));
const FriendsPage = lazy(() => signedIn().then((m) => ({ default: m.FriendsPage })));

/** While the signed-in chunk arrives: the app's own background, no spinner. */
const Loading = () => <div className="h-[100dvh] bg-ink-950" aria-busy="true" />;

export default function App() {
  return (
    <AuthProvider>
      <BrowserRouter>
        <Suspense fallback={<Loading />}>
        <Routes>
          <Route path="/" element={<LandingPage />} />
          <Route path="/login" element={<AuthPage />} />
          {/* Outside RequireAuth: the person following it may have no account */}
          <Route path="/invite/:code" element={<InvitePage />} />

          <Route element={<RequireAuth />}>
            <Route path="/home" element={<MainLayout />}>
              <Route index element={<HomePage />} />
            </Route>
            <Route path="/dm" element={<MainLayout />}>
              <Route element={<MessageLayout />}>
                <Route index element={<FriendsPage />} />
                <Route path=":dmId" element={<DMView />} />
              </Route>
            </Route>
            <Route path="/guild" element={<MainLayout />}>
              <Route index element={<GuildsHome />} />
              {/* The layout sits on :guildId so useParams sees the guild */}
              <Route path=":guildId" element={<GuildLayout />}>
                <Route index element={<GuildIndex />} />
                <Route
                  path="channel/:channelId"
                  element={<GuildChannelView />}
                />
              </Route>
            </Route>
          </Route>
          {/* Anything else would match nothing and render an empty page */}
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
        </Suspense>
      </BrowserRouter>
    </AuthProvider>
  );
}
