import { useEffect, useRef } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useLocation } from "react-router-dom";

/** 路由完成切换后，只中止已经没有消费者的在飞查询。 */
export function useCancelUnobservedQueriesOnNavigation() {
  const queryClient = useQueryClient();
  const location = useLocation();
  const previousLocationKey = useRef(location.key);

  useEffect(() => {
    if (previousLocationKey.current === location.key) return;
    previousLocationKey.current = location.key;
    void queryClient.cancelQueries({
      predicate: (query) => query.state.fetchStatus === "fetching" && query.getObserversCount() === 0,
    });
  }, [location.key, queryClient]);
}
