"use client";

import Markdown, { defaultUrlTransform } from "react-markdown";
import remarkGfm from "remark-gfm";
import rehypeRaw from "rehype-raw";
import rehypeSanitize from "rehype-sanitize";

/* 预览抽屉里按 GitHub README 的样子渲染后端返回的原文，不在前端改写或再摘要。 */
const MD_VIEW =
  "text-[13.5px] leading-[1.65] text-[#1f2328] [overflow-wrap:anywhere] " +
  "[&_h1]:mb-[14px] [&_h1]:border-b [&_h1]:border-[#d0d7de] [&_h1]:pb-2 [&_h1]:text-[20px] [&_h1]:font-semibold " +
  "[&_h2]:mt-[18px] [&_h2]:mb-2 [&_h2]:border-b [&_h2]:border-[#eaeef2] [&_h2]:pb-[5px] [&_h2]:text-[16px] [&_h2]:font-semibold " +
  "[&_h3]:mt-4 [&_h3]:mb-2 [&_h3]:text-[14.5px] [&_h3]:font-semibold " +
  "[&_p]:mb-2.5 " +
  "[&_ul]:mb-3 [&_ul]:pl-5 [&_ol]:mb-3 [&_ol]:pl-5 [&_li]:mb-1 " +
  "[&_pre]:my-2.5 [&_pre]:mb-[14px] [&_pre]:overflow-x-auto [&_pre]:rounded-[6px] [&_pre]:border [&_pre]:border-[#d0d7de] [&_pre]:bg-[#f6f8fa] [&_pre]:p-[12px_14px] [&_pre]:font-mono [&_pre]:text-[12.5px] " +
  "[&_code]:rounded-[4px] [&_code]:bg-[#eff1f3] [&_code]:px-[5px] [&_code]:py-[2px] [&_code]:font-mono [&_code]:text-[12.5px] [&_pre_code]:bg-transparent [&_pre_code]:p-0 " +
  "[&_blockquote]:my-2.5 [&_blockquote]:border-l-3 [&_blockquote]:border-[#d0d7de] [&_blockquote]:pl-3 [&_blockquote]:text-[#57606a] " +
  "[&_table]:mb-3 [&_table]:border-collapse [&_:is(th,td)]:border [&_:is(th,td)]:border-[#d0d7de] [&_:is(th,td)]:px-3 [&_:is(th,td)]:py-1 " +
  "[&_img]:my-2 [&_img]:max-w-full [&_img]:h-auto [&_hr]:my-4 [&_hr]:border-[#d0d7de]";

/* README 里的相对链接与图片按仓库地址解析，只放行 https 且不带凭据的地址。
   没有基准地址时（本地附件）只保留绝对 https 链接，不替它编造一个域名。 */
function readmeUrl(value: string, field: string, sourceUrl: string | null): string | undefined {
  if (!defaultUrlTransform(value)) return undefined;
  if (!sourceUrl) {
    const absolute = URL.parse(value);
    return absolute?.protocol === "https:" && !absolute.username && !absolute.password ? absolute.href : undefined;
  }
  const source = new URL(sourceUrl);
  if (field === "src") {
    source.hostname = "raw.githubusercontent.com";
    source.pathname = source.pathname.replace(/^(\/[^/]+\/[^/]+)\/blob\//, "$1/");
  }
  if (value.startsWith("/") && !value.startsWith("//")) {
    const project = source.pathname.split("/").slice(0, field === "src" ? 4 : 5).join("/");
    value = project + value;
  }
  const resolved = URL.parse(value, source);
  return resolved?.protocol === "https:" && !resolved.username && !resolved.password ? resolved.href : undefined;
}

export default function SourcesMarkdown({ markdown, sourceUrl = null }: { markdown: string; sourceUrl?: string | null }) {
  return (
    <article className={MD_VIEW} aria-label="原文正文">
      <Markdown
        remarkPlugins={[remarkGfm]}
        rehypePlugins={[rehypeRaw, rehypeSanitize]}
        urlTransform={(value, field) => readmeUrl(value, field, sourceUrl)}
        components={{
          a: ({ href, children }) => href
            ? <a href={href} target="_blank" rel="noopener noreferrer">{children}</a>
            : <span>{children}</span>,
          img: ({ src, alt }) => src ? <img src={src} alt={alt ?? ""} loading="lazy" referrerPolicy="no-referrer" /> : null,
        }}
      >
        {markdown}
      </Markdown>
    </article>
  );
}
