import { Suspense } from "react";
import RolesWorkspace from "../../components/roles/roles-workspace";
import { LoadingRegion } from "../../components/ui/states";

export default function RolesPage() {
  return (
    <Suspense fallback={<LoadingRegion label="正在读取目标岗位…" />}>
      <RolesWorkspace />
    </Suspense>
  );
}
