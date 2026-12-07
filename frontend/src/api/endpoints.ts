import { download, request, uploadForm } from "./client";
import type {
  Accepted,
  AccountSession,
  ApiKey,
  ApiKeyCreateRequest,
  ApiKeyCreated,
  AuditEvent,
  Billing,
  CreatedOrg,
  DemoLoad,
  InvitableRole,
  Invitation,
  InvitationPreview,
  LoginRequest,
  LoginResponse,
  Member,
  MfaSetup,
  Monitoring,
  Organization,
  OrgSettingsUpdate,
  Overview,
  Page,
  PlanId,
  RecommendationQuery,
  RecommendationPage,
  RecoveryCodes,
  RedirectUrl,
  RegisterRequest,
  Role,
  Run,
  Session,
  SkuDetail,
  SkuListQuery,
  SkuRow,
  StartRunRequest,
  Upload,
  UploadKind,
} from "./types";

const org = (slug: string) => `/orgs/${encodeURIComponent(slug)}`;

// --- accounts -----------------------------------------------------------------------------------------

export const auth = {
  register: (body: RegisterRequest) =>
    request<Accepted>("/auth/register", { method: "POST", body, handlesAuthErrors: true }),
  verifyEmail: (token: string, password: string) =>
    request<Accepted>("/auth/verify-email", {
      method: "POST",
      body: { token, password },
      handlesAuthErrors: true,
    }),
  resendVerification: (email: string) =>
    request<Accepted>("/auth/resend-verification", {
      method: "POST",
      body: { email },
      handlesAuthErrors: true,
    }),
  login: (body: LoginRequest) =>
    request<LoginResponse>("/auth/login", { method: "POST", body, handlesAuthErrors: true }),
  loginMfa: (code: string) =>
    request<LoginResponse>("/auth/login/mfa", { method: "POST", body: { code }, handlesAuthErrors: true }),
  logout: () => request<undefined>("/auth/logout", { method: "POST", handlesAuthErrors: true }),
  session: (signal?: AbortSignal) =>
    request<Session>("/auth/session", { handlesAuthErrors: true, ...(signal ? { signal } : {}) }),
  forgotPassword: (email: string) =>
    request<Accepted>("/auth/password/forgot", { method: "POST", body: { email }, handlesAuthErrors: true }),
  resetPassword: (token: string, password: string) =>
    request<Accepted>("/auth/password/reset", {
      method: "POST",
      body: { token, password },
      handlesAuthErrors: true,
    }),
};

export const account = {
  updateProfile: (display_name: string) =>
    request<Accepted>("/account", { method: "PATCH", body: { display_name } }),
  changePassword: (current_password: string, new_password: string) =>
    request<Accepted>("/account/password", { method: "POST", body: { current_password, new_password } }),
  sessions: () => request<AccountSession[]>("/account/sessions"),
  revokeSession: (id: string) =>
    request<undefined>(`/account/sessions/${encodeURIComponent(id)}`, { method: "DELETE" }),
  mfaSetup: () => request<MfaSetup>("/account/mfa/setup", { method: "POST" }),
  mfaEnable: (code: string) =>
    request<RecoveryCodes>("/account/mfa/enable", { method: "POST", body: { code } }),
  mfaDisable: (password: string, code: string) =>
    request<Accepted>("/account/mfa/disable", { method: "POST", body: { password, code } }),
  regenerateRecoveryCodes: (code: string) =>
    request<RecoveryCodes>("/account/mfa/recovery-codes", { method: "POST", body: { code } }),
  delete: (password: string) => request<undefined>("/account/delete", { method: "POST", body: { password } }),
};

// --- organizations --------------------------------------------------------------------------------------

export const orgs = {
  create: (name: string) => request<CreatedOrg>("/orgs", { method: "POST", body: { name } }),
  get: (slug: string) => request<Organization>(org(slug)),
  update: (slug: string, body: OrgSettingsUpdate) =>
    request<Organization>(org(slug), { method: "PATCH", body }),
  delete: (slug: string, confirm_slug: string) =>
    request<undefined>(`${org(slug)}/delete`, { method: "POST", body: { confirm_slug } }),
  exportData: (slug: string) => download(`${org(slug)}/export`, `${slug}-export.zip`, undefined, "POST"),

  members: (slug: string) => request<Member[]>(`${org(slug)}/members`),
  changeRole: (slug: string, userId: string, role: Role) =>
    request<undefined>(`${org(slug)}/members/${encodeURIComponent(userId)}`, {
      method: "PATCH",
      body: { role },
    }),
  removeMember: (slug: string, userId: string) =>
    request<undefined>(`${org(slug)}/members/${encodeURIComponent(userId)}`, { method: "DELETE" }),

  invitations: (slug: string) => request<Invitation[]>(`${org(slug)}/invitations`),
  invite: (slug: string, email: string, role: InvitableRole) =>
    request<Invitation>(`${org(slug)}/invitations`, { method: "POST", body: { email, role } }),
  revokeInvitation: (slug: string, id: string) =>
    request<undefined>(`${org(slug)}/invitations/${encodeURIComponent(id)}`, { method: "DELETE" }),

  apiKeys: (slug: string) => request<ApiKey[]>(`${org(slug)}/api-keys`),
  createApiKey: (slug: string, body: ApiKeyCreateRequest) =>
    request<ApiKeyCreated>(`${org(slug)}/api-keys`, { method: "POST", body }),
  revokeApiKey: (slug: string, id: string) =>
    request<undefined>(`${org(slug)}/api-keys/${encodeURIComponent(id)}`, { method: "DELETE" }),

  audit: (slug: string, before?: string, limit = 50) =>
    request<AuditEvent[]>(`${org(slug)}/audit`, { query: { before, limit } }),
};

export const invitations = {
  preview: (token: string) =>
    request<InvitationPreview>("/invitations/preview", {
      method: "POST",
      body: { token },
      handlesAuthErrors: true,
    }),
  accept: (token: string) => request<CreatedOrg>("/invitations/accept", { method: "POST", body: { token } }),
};

// --- data -----------------------------------------------------------------------------------------------

export const data = {
  upload: (
    slug: string,
    kind: UploadKind,
    file: File,
    options: { onProgress?: (fraction: number) => void; signal?: AbortSignal } = {},
  ) => {
    const form = new FormData();
    form.append("kind", kind);
    form.append("file", file, file.name);
    return uploadForm<Upload>(`${org(slug)}/uploads`, form, options);
  },
  uploads: (slug: string, page = 1) => request<Page<Upload>>(`${org(slug)}/uploads`, { query: { page } }),
  getUpload: (slug: string, id: string) => request<Upload>(`${org(slug)}/uploads/${encodeURIComponent(id)}`),
  loadDemo: (slug: string) => request<DemoLoad>(`${org(slug)}/demo`, { method: "POST" }),
  skus: (slug: string, query: SkuListQuery) =>
    request<Page<SkuRow>>(`${org(slug)}/skus`, { query: { ...query } }),
  sku: (slug: string, code: string) => request<SkuDetail>(`${org(slug)}/skus/${encodeURIComponent(code)}`),
};

// --- forecast runs ----------------------------------------------------------------------------------------

export const runs = {
  list: (slug: string, page = 1) => request<Page<Run>>(`${org(slug)}/runs`, { query: { page } }),
  get: (slug: string, id: string) => request<Run>(`${org(slug)}/runs/${encodeURIComponent(id)}`),
  start: (slug: string, body: StartRunRequest) => request<Run>(`${org(slug)}/runs`, { method: "POST", body }),
  cancel: (slug: string, id: string) =>
    request<Run>(`${org(slug)}/runs/${encodeURIComponent(id)}/cancel`, { method: "POST" }),
  activate: (slug: string, id: string) =>
    request<Run>(`${org(slug)}/runs/${encodeURIComponent(id)}/activate`, { method: "POST" }),
};

// --- decisions and monitoring ---------------------------------------------------------------------------

export const decisions = {
  recommendations: (slug: string, query: RecommendationQuery) =>
    request<RecommendationPage>(`${org(slug)}/recommendations`, { query: { ...query } }),
  // POST, so the CSRF header is sent: exports are audited, so another site must not trigger one with a link.
  exportRecommendations: (slug: string, run?: string) =>
    download(
      `${org(slug)}/recommendations/export.csv`,
      `${slug}-purchase-list.csv`,
      run ? { run } : undefined,
      "POST",
    ),
  exportForecasts: (slug: string, run?: string) =>
    download(`${org(slug)}/forecasts/export.csv`, `${slug}-forecasts.csv`, run ? { run } : undefined, "POST"),
  overview: (slug: string) => request<Overview>(`${org(slug)}/overview`),
  monitoring: (slug: string) => request<Monitoring>(`${org(slug)}/monitoring`),
};

// --- billing ------------------------------------------------------------------------------------------------

export const billing = {
  get: (slug: string) => request<Billing>(`${org(slug)}/billing`),
  checkout: (slug: string, plan: PlanId) =>
    request<RedirectUrl>(`${org(slug)}/billing/checkout`, { method: "POST", body: { plan } }),
  portal: (slug: string) => request<RedirectUrl>(`${org(slug)}/billing/portal`, { method: "POST" }),
};
