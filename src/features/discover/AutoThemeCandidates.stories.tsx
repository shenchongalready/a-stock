import { useState } from "react";
import type { Story } from "@ladle/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AUTH_ME_KEY } from "@/api/hooks/auth";
import { autoThemeCandidatesQueryKey } from "@/api/hooks/discover";
import { autoThemeCandidatePageFixture, themesFixture } from "@/api/msw/discover-fixtures";
import { AuthProvider } from "@/app/auth";
import { DiscoverThemes } from "./DiscoverThemes";

const ADMIN = { id: 1, username: "admin", display_name: "管理员", email: null, role: "ADMIN", status: "active" };
const USER = { ...ADMIN, id: 2, username: "user", display_name: "研究员", role: "USER" };

function ThemeRoleStory({ admin }: { admin: boolean }) {
  const [client] = useState(() => {
    const next = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    next.setQueryData(AUTH_ME_KEY, admin ? ADMIN : USER);
    next.setQueryData(["themes", null], themesFixture);
    if (admin) next.setQueryData(autoThemeCandidatesQueryKey(0), autoThemeCandidatePageFixture);
    return next;
  });
  return (
    <div className="mx-auto w-full max-w-5xl bg-page">
      <QueryClientProvider client={client}>
        <AuthProvider><DiscoverThemes /></AuthProvider>
      </QueryClientProvider>
    </div>
  );
}

/** K-31：ADMIN 独立候选、统计、动作与分页视觉。 */
export const AdminCandidates: Story = () => <ThemeRoleStory admin />;

/** K-31：USER 普通主题不混 AUTO，候选分组与动作完全不挂载。 */
export const UserHidden: Story = () => <ThemeRoleStory admin={false} />;
