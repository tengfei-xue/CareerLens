import { redirect } from "next/navigation";

export default function RolesComparePage() {
  redirect("/roles?view=saved&from=compare");
}
