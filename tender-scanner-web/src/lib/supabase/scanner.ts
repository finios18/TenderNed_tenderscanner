import { getSupabase } from "./client";
import { friendlyError } from "./queries";
import { scannerDefinitionSchema, type ScannerDefinition, type ScannerRow } from "../validation/scanner";

export async function scannerRpc<T>(name: string, args?: Record<string, unknown>): Promise<T> {
  const client = getSupabase();
  if (!client) throw new Error("De databaseverbinding ontbreekt.");
  const { data, error } = await client.rpc(name, args);
  if (error) throw new Error(error.code === "42501" ? "Deze pagina is alleen toegankelijk voor beheerders." : friendlyError(error));
  return data as T;
}
export async function loadScannerRows() {
  const rows = await scannerRpc<ScannerRow[]>("scanner_admin_list");
  return rows.map(row => ({ ...row, definition: scannerDefinitionSchema.parse(row.definition) }));
}
export async function saveScanner(definition: ScannerDefinition, revision: number) {
  const parsed = scannerDefinitionSchema.safeParse(definition);
  if (!parsed.success) throw new Error(parsed.error.issues.map(i => `${i.path.join(".")}: ${i.message}`).join(" · "));
  await scannerRpc("scanner_admin_save", { cid: parsed.data.config.id, definition: parsed.data, expected_revision: revision });
}
