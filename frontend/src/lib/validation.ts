export const PASSWORD_MIN = 12;
export const PASSWORD_MAX = 128;

const EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export function emailProblem(value: string): string | null {
  if (!value.trim()) return "Enter your email address.";
  if (!EMAIL.test(value.trim())) return "Enter an email address like name@example.com.";
  return null;
}

/** Mirrors the server's rules so people see problems before submitting; the server still decides. */
export function passwordProblem(password: string, email = ""): string | null {
  if (password.length < PASSWORD_MIN) return `Use at least ${PASSWORD_MIN} characters.`;
  if (password.length > PASSWORD_MAX) return `Use at most ${PASSWORD_MAX} characters.`;
  if (new Set(password).size < 4) return "Use a less repetitive password.";
  const local = email.split("@", 1)[0]?.toLowerCase() ?? "";
  if (local.length >= 4 && password.toLowerCase().includes(local)) {
    return "Do not include your email address in the password.";
  }
  return null;
}

export function codeProblem(value: string): string | null {
  const code = value.replace(/\s/g, "");
  if (!code) return "Enter the code.";
  if (code.length < 6 || code.length > 16) return "Enter the 6-digit code or a recovery code.";
  return null;
}

/** Only same-site paths are allowed as a post-sign-in destination, never another origin. */
export function safeNextPath(value: string | null | undefined): string | null {
  if (!value || !value.startsWith("/") || value.startsWith("//") || value.startsWith("/\\")) return null;
  if (/\p{Cc}/u.test(value)) return null;
  return value;
}

/** Payment pages come from the API; refuse anything but an https address before leaving the app. */
export function httpsUrl(value: string): string {
  const url = new URL(value);
  if (url.protocol !== "https:") throw new Error("Refusing to open a non-https payment page.");
  return url.toString();
}
