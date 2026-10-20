import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import rehypeSanitize from "rehype-sanitize";
import { cn } from "@/lib/cn";
import { safeExternalUrl } from "@/lib/safeExternalUrl";

const safeMarkdownUrlTransform = (url: string) => safeExternalUrl(url) ?? "";

/**
 * 受控 markdown(SPECS ⑧):rehype-sanitize 净化 XSS、禁 raw HTML;外链 rel=noopener。
 */
export function Markdown({ children, className }: { children: string; className?: string }) {
  return (
    <div className={cn("text-sm leading-relaxed text-secondary [&_p]:my-sp-2 [&_li]:my-sp-1 [&_ul]:list-disc [&_ul]:pl-sp-5 [&_strong]:text-primary [&_h1]:text-primary [&_h2]:text-primary [&_h3]:text-primary", className)}>
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        rehypePlugins={[rehypeSanitize]}
        urlTransform={safeMarkdownUrlTransform}
        components={{
          a: ({ children, href, ...props }) => {
            const safeUrl = safeExternalUrl(href);
            return safeUrl ? (
              <a {...props} href={safeUrl} target="_blank" rel="noopener noreferrer" className="text-brand hover:text-brand-hover">
                {children}
              </a>
            ) : <>{children}</>;
          },
        }}
      >
        {children}
      </ReactMarkdown>
    </div>
  );
}
