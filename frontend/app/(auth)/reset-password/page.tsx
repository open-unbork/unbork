import type { Metadata } from "next"
import { ResetPasswordForm } from "./reset-password-form"

export const metadata: Metadata = {
  title: "Choose a new password — unbork",
  // The link carries a live token in its query string: send no referrer.
  referrer: "no-referrer",
}

export default function ResetPasswordPage() {
  return <ResetPasswordForm />
}
