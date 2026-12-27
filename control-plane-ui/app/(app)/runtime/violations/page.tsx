import { redirect } from "next/navigation";

/** Blocked requests are listed in the Audit Explorer. */
export default function ViolationsRedirect() {
  redirect("/runtime/audit?type=enforcement&decision=DENY");
}
