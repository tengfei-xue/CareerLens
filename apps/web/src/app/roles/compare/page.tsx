import { redirect } from "next/navigation";
import "./compare.css";

export default function RolesComparePage() {
  redirect("/roles?view=saved&from=compare");
}
