import { Link } from "react-router-dom";
import { Compass } from "lucide-react";
import { Placeholder } from "@/components/ui/Placeholder";

export default function NotFoundPage() {
  return (
    <Placeholder
      icon={<Compass size={32} aria-hidden />}
      title="页面不存在"
      badge={null}
      description={
        <>
          没有这个页面。
          <Link to="/" className="ml-sp-1 text-brand hover:text-brand-hover">
            回今日
          </Link>
        </>
      }
    />
  );
}
