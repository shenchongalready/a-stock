import { useLayoutEffect, useState } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import LoginPage from "./LoginPage";

function LoginThemeStory({ theme }: { theme: "light" | "dark" }) {
  const [client] = useState(() => new QueryClient({ defaultOptions: { mutations: { retry: false } } }));
  useLayoutEffect(() => {
    const root = document.documentElement;
    const previousTheme = root.dataset.theme;
    const previousColorScheme = root.style.colorScheme;
    root.dataset.theme = theme;
    root.style.colorScheme = theme;
    return () => {
      if (previousTheme === undefined) delete root.dataset.theme;
      else root.dataset.theme = previousTheme;
      root.style.colorScheme = previousColorScheme;
      client.clear();
    };
  }, [client, theme]);
  return (
    <div className="-m-6 min-h-screen bg-page text-primary">
      <QueryClientProvider client={client}>
        <MemoryRouter initialEntries={["/login"]} future={{ v7_relativeSplatPath: true, v7_startTransition: true }}>
          <LoginPage />
        </MemoryRouter>
      </QueryClientProvider>
    </div>
  );
}

export const Light = () => <LoginThemeStory theme="light" />;
export const Dark = () => <LoginThemeStory theme="dark" />;
