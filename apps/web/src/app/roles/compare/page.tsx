import Link from "next/link";
export default function RolesComparePage() {
  return (
    <main className="legacy-route-notice">
      <h1>岗位匹配已调整</h1>
      <p>现在系统会为每个目标岗位分别展示个人背景匹配情况。请选择一个岗位查看对应的准备重点。</p>
      <Link className="btn btn-primary" href="/roles">查看目标岗位</Link>
    </main>
  );
}
