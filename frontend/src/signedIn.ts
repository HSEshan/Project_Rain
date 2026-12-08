/**
 * Everything behind sign-in, as one module so it builds into one chunk.
 *
 * App.tsx loads it with `lazy`, so a visitor to the landing page downloads the
 * landing page, not the whole app. Keep signed-in routes here; anything App
 * imports directly lands in the first download again.
 */
export { MainLayout } from "./MainLayout";
export { MessageLayout } from "./messages/MessageLayout";
export { DMView } from "./messages/DMView";
export { GuildLayout } from "./guild/GuildLayout";
export { default as GuildsHome } from "./guild/GuildsHome";
export { default as GuildChannelView } from "./guild/GuildChannelView";
export { default as GuildIndex } from "./guild/GuildIndex";
export { default as HomePage } from "./home/HomePage";
export { default as FriendsPage } from "./friends/FriendsPage";
