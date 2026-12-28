import { redirect } from "next/navigation";

/** Approval requests live under Runtime → Approvals. */
export default function ReviewApprovalsRedirect() {
  redirect("/governance/approvals");
}
