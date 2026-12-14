import { PGlite } from "@electric-sql/pglite";
import { readFile } from "node:fs/promises";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { newScannerDefinition, scannerDefinitionSchema } from "../src/lib/validation/scanner";

const admin = "11111111-1111-4111-8111-111111111111";
const customer = "22222222-2222-4222-8222-222222222222";
const unverified = "33333333-3333-4333-8333-333333333333";
let db: PGlite;
function definition() {
  const d = newScannerDefinition(); d.name = "Testbedrijf"; d.config.id = "testbedrijf";
  d.config.filters = { cpv_whitelist: ["72000000"], keywords: ["data"] };
  d.prompt = "Beoordeel data-inhuur en geef JSON met decision GO, MAYBE of NO_GO.";
  return d;
}
async function asUser(id: string) {
  await db.exec("reset role"); await db.query("select set_config('request.jwt.claim.sub',$1,false)", [id]);
  await db.exec("set role authenticated");
}
async function save(d = definition(), revision = 0) {
  return db.query("select public.scanner_admin_save($1,$2::jsonb,$3)", [d.config.id, JSON.stringify(d), revision]);
}
beforeAll(async () => {
  db = new PGlite();
  await db.exec(`create role anon; create role authenticated; create schema auth;
    create table auth.users(id uuid primary key,email_confirmed_at timestamptz);
    create function auth.uid() returns uuid language sql stable as $$ select nullif(current_setting('request.jwt.claim.sub',true),'')::uuid $$;
    grant usage on schema auth,public to anon,authenticated;
    grant execute on function auth.uid() to anon,authenticated;`);
  await db.exec(await readFile(new URL("../../database/001_scanner.sql", import.meta.url), "utf8"));
  await db.exec(await readFile(new URL("../../database/002_managed_settings.sql", import.meta.url), "utf8"));
  await db.query("insert into auth.users values($1,now()),($2,now()),($3,null)", [admin, customer, unverified]);
  await db.query("insert into scanner.admins values($1),($2)", [admin, unverified]);
}, 60000);
afterAll(async () => { await db?.close(); });

describe.sequential("Scannerbeheer: databasegrenzen en revisies", () => {
  it("weigert anonieme, klant- en ongeverifieerde beheertoegang", async () => {
    await db.exec("set role anon");
    await expect(db.exec("select public.scanner_admin_list()")).rejects.toThrow(/permission denied/);
    for (const id of [customer, unverified]) {
      await asUser(id);
      expect((await db.query<{ ok: boolean }>("select public.scanner_is_admin() ok")).rows[0].ok).toBe(false);
      await expect(db.exec("select public.scanner_admin_list()")).rejects.toThrow(/beheerders/);
      await expect(db.exec("select public.scanner_admin_customers()")).rejects.toThrow(/beheerders/);
      await expect(save()).rejects.toThrow(/beheerders/);
      await expect(db.exec("select public.scanner_admin_request('testbedrijf')")).rejects.toThrow(/beheerders/);
    }
  });
  it("slaat instellingen en wijzigingshistorie atomair op", async () => {
    await asUser(admin); await save();
    const { rows } = await db.query<{ result: { revision: number; definition: unknown }[] }>("select public.scanner_admin_list() result");
    expect(rows[0].result[0].revision).toBe(1);
    expect(scannerDefinitionSchema.parse(rows[0].result[0].definition)).toEqual(definition());
    await db.exec("reset role");
    expect((await db.query("select * from scanner.settings_history")).rows).toHaveLength(1);
  });
  it("weigert verouderde revisies zonder de configuratie te overschrijven", async () => {
    await asUser(admin);
    const d = definition(); d.name = "Gewijzigd"; await save(d, 1);
    await expect(save(definition(), 1)).rejects.toThrow(/elders gewijzigd/);
    await expect(save(definition(), 0)).rejects.toThrow(/elders gewijzigd/);
    const { rows } = await db.query<{ result: { revision: number; definition: { name: string } }[] }>("select public.scanner_admin_list() result");
    expect(rows[0].result[0].revision).toBe(2); expect(rows[0].result[0].definition.name).toBe("Gewijzigd");
  });
  it("valideert ook rechtstreekse RPC-aanroepen, los van het formulier", async () => {
    await asUser(admin);
    const bad = [
      { ...definition(), send_email: true },
      { ...definition(), run_time: "99:00" },
      { ...definition(), prompt: "" },
    ];
    const empty = definition(); empty.config.api.typeOpdracht = { D: false }; bad.push(empty);
    const date = definition(); date.config.schedule.start_date = "2026-02-30"; bad.push(date);
    const cpv = definition(); cpv.config.filters.cpv_whitelist = ["7200"]; bad.push(cpv);
    for (const d of bad) { expect(scannerDefinitionSchema.safeParse(d).success).toBe(false); await expect(save(d, 2)).rejects.toThrow(); }
    await expect(db.query("select public.scanner_admin_save('testbedrijf',$1::jsonb,2)", [JSON.stringify({ ...definition(), SMTP_PASSWORD: "forbidden" })])).rejects.toThrow();
  });
  it("registreert een verzoek en schermt tabellen en uitvoeringsfouten af", async () => {
    await asUser(admin); await db.exec("select public.scanner_admin_request('testbedrijf')");
    const { rows } = await db.query<{ result: { requested_at: string; handled_at: null }[] }>("select public.scanner_admin_list() result");
    expect(rows[0].result[0].requested_at).toBeTruthy(); expect(rows[0].result[0].handled_at).toBeNull();
    for (const table of ["admins", "settings", "settings_history"]) await expect(db.exec(`select * from scanner.${table}`)).rejects.toThrow(/permission denied/);
    await db.exec("reset role; set role scanner_worker");
    expect((await db.query("select * from scanner.settings")).rows).toHaveLength(1);
    await expect(db.exec("select * from scanner.admins")).rejects.toThrow(/permission denied/);
    await expect(db.exec("select public.scanner_admin_list()")).rejects.toThrow(/permission denied/);
  });
  it("importeert de echte HoB- en Jan Snel-profielen zonder bestaande instellingen te vervangen", async () => {
    await db.exec("reset role");
    const sql = await readFile(new URL("../../database/managed-profile-import.sql", import.meta.url), "utf8");
    await db.exec(sql); await db.exec(sql);
    const { rows } = await db.query<{ definition: unknown }>("select definition from scanner.settings where company_id in ('hob','jan-snel')");
    expect(rows).toHaveLength(2);
    for (const row of rows) expect(scannerDefinitionSchema.parse(row.definition).send_email).toBe(false);
    expect((await db.query<{ name: string }>("select definition->>'name' name from scanner.settings where company_id='testbedrijf'")).rows[0].name).toBe("Gewijzigd");
  });
});
