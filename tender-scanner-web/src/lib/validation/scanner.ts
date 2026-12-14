import { z } from "zod";

const day = z.string().regex(/^\d{4}-\d{2}-\d{2}$/).refine(v => {
  const date = new Date(`${v}T00:00:00Z`);
  return Number.isFinite(date.getTime()) && date.toISOString().slice(0, 10) === v;
}, "Vul een geldige datum in.");
const toggles = (codes: string[]) => z.record(z.string(), z.boolean()).refine(
  v => Object.keys(v).every(k => codes.includes(k)) && Object.values(v).some(Boolean),
  "Kies minstens één optie per filtergroep.",
);
export const scannerDefinitionSchema = z.object({
  name: z.string().trim().min(1).max(250),
  run_time: z.string().regex(/^([01]\d|2[0-3]):[0-5]\d$/, "Vul een geldig tijdstip in."),
  send_email: z.boolean(), recipient: z.union([z.literal(""), z.email()]).refine(v => v.length <= 320),
  prompt: z.string().trim().min(1, "Vul de beoordelingscriteria in.").max(30000),
  config: z.object({
    schema_version: z.literal(1), id: z.string().regex(/^[a-z0-9][a-z0-9_-]{0,63}$/, "Gebruik een bedrijfs-ID met kleine letters, cijfers, - of _."),
    prompt_file: z.literal("__managed__"),
    api: z.object({ publicatieType: toggles(["MAC", "VAK", "AAO", "VBE", "REC", "AGO", "AAW"]), typeOpdracht: toggles(["D", "L", "W"]), nationaalOfEuropees: toggles(["NL", "EU"]) }).strict(),
    filters: z.object({
      cpv_whitelist: z.array(z.string().regex(/^\d{8}(?:-\d)?$/, "Een CPV-code bestaat uit acht cijfers, eventueel met controlecijfer.")).min(1).max(10000),
      keywords: z.array(z.string().trim().min(1).max(150)).min(1).max(300),
    }).strict(),
    schedule: z.object({ enabled: z.boolean(), interval_days: z.union([z.literal(1), z.literal(2), z.literal(3), z.literal(7), z.literal(14)]), start_date: day }).strict(),
    retrieval: z.object({ first_publication_date: day, overlap_days: z.number().int().min(0).max(30), through: z.literal("yesterday") }).strict(),
    scan: z.object({ days: z.number().int().min(0).max(36500), pages: z.number().int().min(1).max(10000), throttle: z.number().min(0).max(60), zip_max_mb: z.number().min(0.001).max(10240), zip_follow_nested: z.boolean(), analyze_openai: z.boolean(), openai_model: z.string().trim().min(1).max(100).optional() }).strict(),
  }).strict(),
}).strict().superRefine((v, ctx) => {
  if (v.send_email && !v.recipient) ctx.addIssue({ code: "custom", path: ["recipient"], message: "Vul een ontvangstadres in voordat je mailen inschakelt." });
});
export type ScannerDefinition = z.infer<typeof scannerDefinitionSchema>;
export type ScannerRow = {
  company_id: string; definition: ScannerDefinition; revision: number; updated_at: string;
  requested_at: string | null; handled_at: string | null; retrieved_through: string | null; last_completed_day: string | null;
  latest_run: { status: string; started_at: string; window_from: string; window_through: string; github_url: string } | null;
};
export function newScannerDefinition(): ScannerDefinition {
  const today = new Intl.DateTimeFormat("sv-SE", { timeZone: "Europe/Amsterdam" }).format(new Date());
  return {
    name: "", run_time: "07:15", send_email: false, recipient: "", prompt: "",
    config: {
      schema_version: 1, id: "", prompt_file: "__managed__",
      api: { publicatieType: { VAK: true, AAO: true, REC: true }, typeOpdracht: { D: true, L: true }, nationaalOfEuropees: { NL: true, EU: true } },
      filters: { cpv_whitelist: [], keywords: [] }, schedule: { enabled: false, interval_days: 7, start_date: today },
      retrieval: { first_publication_date: today, overlap_days: 2, through: "yesterday" },
      scan: { days: 8, pages: 1000, throttle: 0.25, zip_max_mb: 200, zip_follow_nested: false, analyze_openai: true },
    },
  };
}
