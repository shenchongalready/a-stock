import { Component, type ErrorInfo, type ReactNode } from "react";

interface Props {
  children: ReactNode;
}
interface State {
  error: Error | null;
}

/**
 * 全局错误边界(FRONTEND_ARCHITECTURE §4)。单块失败不拖垮整页的细粒度边界 P1 再下放到各 DataBlock。
 * 友好态:不暴露 stack,提供重试。
 */
export class ErrorBoundary extends Component<Props, State> {
  state: State = { error: null };

  static getDerivedStateFromError(error: Error): State {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    console.error("UI 错误边界捕获:", error, info.componentStack);
  }

  private reset = () => this.setState({ error: null });

  render(): ReactNode {
    if (this.state.error) {
      return (
        <div className="flex h-screen flex-col items-center justify-center gap-sp-4 bg-page px-sp-4 text-center">
          <h1 className="text-xl font-semibold text-primary">页面出错了</h1>
          <p className="max-w-md text-sm text-secondary">
            渲染时遇到意外错误。可重试;若反复出现请反馈给团队。
          </p>
          <button
            type="button"
            onClick={this.reset}
            className="rounded-btn bg-brand px-sp-4 py-sp-2 text-sm font-medium text-on-dark transition-colors hover:bg-brand-hover"
          >
            重试
          </button>
        </div>
      );
    }
    return this.props.children;
  }
}
