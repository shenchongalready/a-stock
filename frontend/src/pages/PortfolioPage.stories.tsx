import { useState } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { investmentAccountsEmptyFixture, investmentAccountsFixture } from "@/api/msw/portfolio-fixtures";
import PortfolioPage from "./PortfolioPage";

/** FE-AUDIT-007B:真实零账户保留页头与建户动作，不挂载统计、分析 tabs 或成交弹窗。 */
export const ZeroAccounts = () => {
  const [client] = useState(() => {
    const next = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
    next.setQueryData(["investment-accounts"], investmentAccountsEmptyFixture);
    return next;
  });
  return (
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={["/portfolio"]}>
        <div className="mx-auto w-full max-w-6xl p-sp-4">
          <PortfolioPage />
        </div>
      </MemoryRouter>
    </QueryClientProvider>
  );
};

/** FE-BACKLOG-021B:目标模式不读取/改名实盘持仓，只呈现独立数据源尚未落地的诚实空态。 */
export const TargetModeTruth = () => {
  const [client] = useState(() => {
    const next = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
    next.setQueryData(["investment-accounts"], investmentAccountsFixture);
    return next;
  });
  return (
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={["/portfolio?account=1&mode=target"]}>
        <div className="mx-auto w-full max-w-6xl p-sp-4">
          <PortfolioPage />
        </div>
      </MemoryRouter>
    </QueryClientProvider>
  );
};
