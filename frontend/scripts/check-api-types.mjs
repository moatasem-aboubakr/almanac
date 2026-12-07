#!/usr/bin/env node
/*
 * Compare the hand-written response types in src/api/types.ts with the backend's OpenAPI schema, so the
 * two cannot drift apart silently.
 *
 *   npm run check:api                                   # reads http://localhost:8000/api/openapi.json
 *   npm run check:api -- path/to/openapi.json           # or a saved copy
 *   npm run check:api -- https://staging.example.com/api/openapi.json
 *
 * For each OpenAPI schema mapped below, it reports fields the schema has and the interface lacks, required
 * fields of the interface the schema lacks, and fields the schema allows to be null that the interface does
 * not. Schemas without a mapping, and JSON endpoints without a schema, are listed as unchecked.
 */
import { readFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

import ts from "typescript";

/** OpenAPI schema name -> interface in src/api/types.ts. */
const MAPPING = {
  Accepted: "Accepted",
  ApiKeyCreatedOut: "ApiKeyCreated",
  ApiKeyIn: "ApiKeyCreateRequest",
  ApiKeyOut: "ApiKey",
  AuditEventOut: "AuditEvent",
  BillingOut: "Billing",
  DemoOut: "DemoLoad",
  InvitationOut: "Invitation",
  InvitationPreviewOut: "InvitationPreview",
  LimitsOut: "PlanLimits",
  LoginIn: "LoginRequest",
  LoginOut: "LoginResponse",
  MemberOut: "Member",
  MfaSetupOut: "MfaSetup",
  OrgOut: "Organization",
  OrgSummary: "OrgSummary",
  OrgUpdateIn: "OrgSettingsUpdate",
  PlanOut: "PlanOffer",
  RecoveryCodesOut: "RecoveryCodes",
  RedirectOut: "RedirectUrl",
  RegisterIn: "RegisterRequest",
  RunDetailOut: "Run",
  RunIn: "StartRunRequest",
  RunOut: "Run",
  RunPage: "Page",
  SessionInfo: "AccountSession",
  SessionOut: "Session",
  UploadOut: "Upload",
  UploadPage: "Page",
  UserOut: "SessionUser",
};

/** Schemas of requests the SPA builds inline, or of endpoints it does not call. */
const IGNORED = new Set(["HTTPValidationError", "ValidationError", "WebhookOut"]);

const here = path.dirname(fileURLToPath(import.meta.url));
const typesFile = path.resolve(here, "../src/api/types.ts");

async function loadSpec(source) {
  if (/^https?:\/\//.test(source)) {
    const response = await fetch(source);
    if (!response.ok) throw new Error(`${source}: HTTP ${response.status}`);
    return response.json();
  }
  return JSON.parse(await readFile(source, "utf8"));
}

/** Every exported interface of types.ts as name -> { prop -> { optional, nullable } }. */
function interfaces() {
  const program = ts.createProgram([typesFile], { strict: true, noEmit: true });
  const checker = program.getTypeChecker();
  const file = program.getSourceFile(typesFile);
  const out = new Map();
  ts.forEachChild(file, (node) => {
    if (!ts.isInterfaceDeclaration(node)) return;
    const props = new Map();
    for (const symbol of checker.getPropertiesOfType(checker.getTypeAtLocation(node))) {
      const type = checker.getTypeOfSymbolAtLocation(symbol, node);
      const parts = type.isUnion() ? type.types : [type];
      props.set(symbol.name, {
        optional: (symbol.flags & ts.SymbolFlags.Optional) !== 0,
        nullable: parts.some((t) => (t.flags & ts.TypeFlags.Null) !== 0),
      });
    }
    out.set(node.name.text, props);
  });
  return out;
}

function schemaAllowsNull(schema) {
  if (schema.nullable || schema.type === "null") return true;
  if (Array.isArray(schema.type) && schema.type.includes("null")) return true;
  return (schema.anyOf ?? schema.oneOf ?? []).some(schemaAllowsNull);
}

function compare(schemaName, schema, interfaceName, props) {
  const problems = [];
  const fields = schema.properties ?? {};
  const required = new Set(schema.required ?? []);
  for (const [field, fieldSchema] of Object.entries(fields)) {
    const prop = props.get(field);
    if (!prop) {
      problems.push(`${field}: sent by the API, missing from ${interfaceName}`);
      continue;
    }
    if (schemaAllowsNull(fieldSchema) && !prop.nullable && !prop.optional) {
      problems.push(`${field}: may be null in the API, not in ${interfaceName}`);
    }
  }
  for (const [field, prop] of props) {
    if (!(field in fields) && !prop.optional) {
      problems.push(`${field}: required in ${interfaceName}, not in the API's ${schemaName}`);
    }
    if (field in fields && !prop.optional && !required.has(field) && !schemaName.endsWith("In")) {
      problems.push(`${field}: required in ${interfaceName}, optional in the API's ${schemaName}`);
    }
  }
  return problems;
}

/** JSON endpoints whose successful response has no schema: their types cannot be checked here. */
function untypedEndpoints(spec) {
  const out = [];
  for (const [route, methods] of Object.entries(spec.paths ?? {})) {
    for (const [method, operation] of Object.entries(methods)) {
      const ok = operation.responses?.["200"] ?? operation.responses?.["201"];
      const json = ok?.content?.["application/json"];
      if (!json) continue;
      const schema = json.schema ?? {};
      if (!schema.$ref && !(schema.type === "array" && schema.items?.$ref))
        out.push(`${method.toUpperCase()} ${route}`);
    }
  }
  return out;
}

const source = process.argv[2] ?? "http://localhost:8000/api/openapi.json";
const spec = await loadSpec(source);
const types = interfaces();
const schemas = spec.components?.schemas ?? {};
let failures = 0;

for (const [schemaName, schema] of Object.entries(schemas)) {
  if (IGNORED.has(schemaName)) continue;
  const interfaceName = MAPPING[schemaName];
  // Request bodies the SPA builds inline (`{ email }`, `{ code }`) have no interface of their own.
  if (!interfaceName && schemaName.endsWith("In")) continue;
  if (!interfaceName) {
    console.log(`unchecked: schema ${schemaName} has no interface mapping in scripts/check-api-types.mjs`);
    continue;
  }
  const props = types.get(interfaceName);
  if (!props) {
    console.log(`FAIL ${schemaName}: interface ${interfaceName} not found in src/api/types.ts`);
    failures += 1;
    continue;
  }
  for (const problem of compare(schemaName, schema, interfaceName, props)) {
    console.log(`FAIL ${schemaName} -> ${interfaceName}: ${problem}`);
    failures += 1;
  }
}
for (const endpoint of untypedEndpoints(spec)) {
  console.log(`unchecked: ${endpoint} returns JSON without a response schema`);
}
console.log(
  failures ? `${failures} difference(s) between the API and src/api/types.ts.` : "API types match.",
);
process.exitCode = failures ? 1 : 0;
