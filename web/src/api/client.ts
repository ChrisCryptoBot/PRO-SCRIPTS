import type {
  AuditEntry,
  CaseRecord,
  CloudAuthResponse,
  CloudReserveResponse,
  CloudSettleResponse,
  CloudSubmitResponse,
  CloudVerifyCardResponse,
  CloudVerifyStage1Response,
  CloudWalletBalance,
  CloudWalletTx,
  CommentEntry,
  FrontMatterFields,
  FrontMatterPreviewResponse,
  GainMode,
  GateResponse,
  ChainStatus,
  HealthResponse,
  IndexResponse,
  IndexSpec,
  ExpectedNamesResponse,
  InboxStatus,
  ItemsResponse,
  JobSummary,
  LinesResponse,
  PagesResponse,
  PortalPayload,
  ReporterProfile,
  RunRow,
  StageName,
  StageRow,
  TeamMember,
  WorkspaceConfig,
} from './types';

export class ApiError extends Error {
  status: number;
  detail: unknown;

  constructor(status: number, message: string, detail?: unknown) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.detail = detail;
  }
}

export const LS_WHO_KEY = 'pro_scripts.who';
export const LS_PROFILE_KEY = 'pro_scripts.reporter_profile';
export const LS_SCOPED_PROFILES_KEY = 'pro_scripts.scoped_profiles';
export const LS_LOCAL_MEMBERS_KEY = 'pro_scripts.workstation_profiles';
export const LS_REMEMBER_KEY = 'pro_scripts.remember_workstation';

export const DEFAULT_LOCAL_PROFILES: TeamMember[] = [
  {
    id: 'local-jordan',
    name: 'Jordan Vance',
    email: 'jordan.vance@example.com',
    phone: '(512) 555-0194',
    provider: 'google',
    credit_balance: 25,
    role: 'Reporter',
    active: true,
    csr: '',
    expires: '',
    short_name: '',
    title: '',
    pin: '',
    license_key: '',
    last_used_at: '2026-11-16T21:00:00Z',
  },
];

export function getReviewer(): string {
  try {
    const val = localStorage.getItem(LS_WHO_KEY)?.trim();
    if (
      !val ||
      val === 'Riley Scopist' ||
      val === 'Private Session'
    ) {
      return 'Jordan Vance';
    }
    return val;
  } catch {
    return 'Jordan Vance';
  }
}

export function setReviewer(who: string): void {
  try {
    localStorage.setItem(LS_WHO_KEY, who.trim() || 'Jordan Vance');
  } catch {
    // ignore storage errors
  }
}

export function normalizePhoneDigits(phone: string): string {
  return (phone || '').replace(/\D+/g, '');
}

export function filterLegacySeedAccounts(members: TeamMember[]): TeamMember[] {
  return members.filter(
    (m) =>
      !(
        (m.id === 'mem-1' && (m.name || '').trim() === 'Riley Scopist') ||
        // the second built-in demo member from older builds (seeded with a .local email address)
        (m.id === 'mem-2' && /\.local$/i.test((m.email || '').trim())) ||
        ((m.name || '').trim().toLowerCase() === 'private session' && !(m.email || '').trim())
      )
  );
}

export function getActiveLocalAccount(who: string): TeamMember | undefined {
  const key = (who || '').trim().toLowerCase();
  const list = getLocalWorkstationProfiles();
  return list.find((m) => m.name.trim().toLowerCase() === key) ?? list[0];
}

export function getLocalWorkstationProfiles(): TeamMember[] {
  try {
    const raw = localStorage.getItem(LS_LOCAL_MEMBERS_KEY);
    if (!raw) return DEFAULT_LOCAL_PROFILES.map((m) => ({ ...m }));
    const parsed = JSON.parse(raw) as TeamMember[];
    if (!Array.isArray(parsed)) {
      return DEFAULT_LOCAL_PROFILES.map((m) => ({ ...m }));
    }
    const filtered = filterLegacySeedAccounts(parsed);
    if (parsed.length > 0 && filtered.length === 0) {
      return DEFAULT_LOCAL_PROFILES.map((m) => ({ ...m }));
    }
    return filtered;
  } catch {
    return DEFAULT_LOCAL_PROFILES.map((m) => ({ ...m }));
  }
}

export function saveLocalWorkstationProfiles(members: TeamMember[]): void {
  try {
    localStorage.setItem(LS_LOCAL_MEMBERS_KEY, JSON.stringify(filterLegacySeedAccounts(members)));
  } catch {
    // ignore
  }
}

export function saveLocalWorkstationProfile(member: Partial<TeamMember> & { name: string }): TeamMember[] {
  const list = getLocalWorkstationProfiles();
  const key = member.name.trim().toLowerCase();
  const idx = list.findIndex(
    (m) => (member.id && m.id === member.id) || m.name.trim().toLowerCase() === key
  );
  const nextEntry: TeamMember =
    idx >= 0
      ? { ...list[idx], ...member }
      : {
          id: member.id || `local-${Date.now()}`,
          name: member.name.trim(),
          email: (member.email || '').trim(),
          phone: (member.phone || '').trim(),
          provider: member.provider || 'email',
          credit_balance: member.credit_balance ?? 100,
          role: member.role || 'Reporter',
          active: member.active ?? true,
          csr: (member.csr || '').trim(),
          expires: (member.expires || '').trim(),
          short_name: (member.short_name || '').trim(),
          title: (member.title || '').trim(),
          pin: (member.pin || '').trim(),
          license_key: (member.license_key || '').trim(),
          last_used_at: member.last_used_at,
        };
  if (idx >= 0) {
    list[idx] = nextEntry;
  } else {
    list.push(nextEntry);
  }
  saveLocalWorkstationProfiles(list);
  return list;
}

export function removeLocalWorkstationProfile(idOrName: string): TeamMember[] {
  const key = idOrName.trim().toLowerCase();
  const next = getLocalWorkstationProfiles().filter(
    (m) => m.id.toLowerCase() !== key && m.name.trim().toLowerCase() !== key
  );
  saveLocalWorkstationProfiles(next);
  return next;
}

export function getScopedLocalProfile(who: string): ReporterProfile {
  const key = (who || 'Private Session').trim().toLowerCase();
  try {
    const raw = localStorage.getItem(LS_SCOPED_PROFILES_KEY);
    const map = raw ? (JSON.parse(raw) as Record<string, ReporterProfile>) : {};
    if (map[key]) return { ...map[key] };
  } catch {
    // ignore
  }
  const member = getLocalWorkstationProfiles().find(
    (m) => m.name.trim().toLowerCase() === key
  );
  return {
    full_name: member?.short_name ? member.name : '',
    short_name: member?.short_name || '',
    csr: member?.csr || '',
    expires: member?.expires || '',
    title: member?.title || '',
  };
}

export function setScopedLocalProfile(who: string, profile: ReporterProfile): void {
  const key = (who || profile.full_name || 'Private Session').trim().toLowerCase();
  try {
    const raw = localStorage.getItem(LS_SCOPED_PROFILES_KEY);
    const map = raw ? (JSON.parse(raw) as Record<string, ReporterProfile>) : {};
    map[key] = { ...profile };
    localStorage.setItem(LS_SCOPED_PROFILES_KEY, JSON.stringify(map));
    localStorage.setItem(LS_PROFILE_KEY, JSON.stringify(profile));
  } catch {
    // ignore
  }
  saveLocalWorkstationProfile({
    name: who.trim() || profile.full_name,
    csr: profile.csr,
    expires: profile.expires,
    short_name: profile.short_name,
    title: profile.title,
  });
}

async function req<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    // job state changes under the app (stages, decisions): never answer from the HTTP cache
    cache: 'no-store',
    ...init,
    headers: {
      ...(init?.body ? { 'Content-Type': 'application/json' } : {}),
      ...(init?.headers ?? {}),
    },
  });
  const text = await res.text();
  let data: unknown = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = text;
    }
  }
  if (!res.ok) {
    const obj = typeof data === 'object' && data !== null ? (data as Record<string, unknown>) : null;
    const msg =
      (typeof obj?.detail === 'string' && obj.detail) ||
      (typeof obj?.error === 'string' && obj.error) ||
      (typeof obj?.message === 'string' && obj.message) ||
      `HTTP ${res.status}`;
    throw new ApiError(res.status, msg, data);
  }
  return data as T;
}

export const api = {
  health(): Promise<HealthResponse> {
    return req('/api/health');
  },

  listJobs(): Promise<{ jobs: JobSummary[] }> {
    return req('/api/jobs');
  },

  getJob(jobId: string): Promise<JobSummary> {
    return req(`/api/jobs/${encodeURIComponent(jobId)}`);
  },

  createJob(fields: Record<string, unknown>, who = getReviewer()): Promise<JobSummary> {
    return req('/api/jobs', {
      method: 'POST',
      body: JSON.stringify({ who, fields }),
    });
  },

  importJob(
    jobPath: string,
    record?: { start?: number | null; end?: number | null },
    who = getReviewer()
  ): Promise<JobSummary> {
    return req('/api/jobs/import', {
      method: 'POST',
      body: JSON.stringify({ who, job_path: jobPath, record: record ?? {} }),
    });
  },

  getPages(jobId: string): Promise<PagesResponse> {
    return req(`/api/jobs/${encodeURIComponent(jobId)}/pages`);
  },

  getLines(jobId: string): Promise<LinesResponse> {
    return req(`/api/jobs/${encodeURIComponent(jobId)}/lines`);
  },

  editLine(
    jobId: string,
    payload: {
      line_id: string;
      expect: string;
      op: 'edit' | 'relabel' | 'split' | 'merge' | 'insert' | 'delete';
      text?: string;
      code?: string;
      at?: number;
      next_id?: string;
      next_expect?: string;
      confirm_protected?: boolean;
      who?: string;
    }
  ): Promise<Record<string, unknown>> {
    return req(`/api/jobs/${encodeURIComponent(jobId)}/lines/edit`, {
      method: 'POST',
      body: JSON.stringify({
        who: payload.who ?? getReviewer(),
        ...payload,
      }),
    });
  },

  getItems(jobId: string): Promise<ItemsResponse> {
    return req(`/api/jobs/${encodeURIComponent(jobId)}/items`);
  },

  refreshItems(jobId: string): Promise<{ counts: Record<string, number> }> {
    return req(`/api/jobs/${encodeURIComponent(jobId)}/items/refresh`, {
      method: 'POST',
    });
  },

  decideItem(
    jobId: string,
    itemId: string,
    payload: {
      action: 'accept' | 'edit' | 'reject' | 'keep';
      edit?: string | Record<string, unknown>;
      note?: string;
      confirm_protected?: boolean;
      who?: string;
    }
  ): Promise<Record<string, unknown>> {
    return req(
      `/api/jobs/${encodeURIComponent(jobId)}/items/${encodeURIComponent(itemId)}/decide`,
      {
        method: 'POST',
        body: JSON.stringify({
          who: payload.who ?? getReviewer(),
          ...payload,
        }),
      }
    );
  },

  bulkAcceptItems(
    jobId: string,
    itemIds: string[],
    who = getReviewer()
  ): Promise<{ done: unknown[] }> {
    return req(`/api/jobs/${encodeURIComponent(jobId)}/items/bulk-accept`, {
      method: 'POST',
      body: JSON.stringify({ who, item_ids: itemIds }),
    });
  },

  /** Confirm the on-record window. Both values are SECONDS into the recording (end null = to the end). */
  setRecord(
    jobId: string,
    startSec: number,
    endSec: number | null,
    who = getReviewer()
  ): Promise<Record<string, unknown>> {
    return req(`/api/jobs/${encodeURIComponent(jobId)}/record`, {
      method: 'POST',
      body: JSON.stringify({ who, start: startSec, end: endSec }),
    });
  },

  getStages(jobId: string): Promise<{ stages: StageRow[]; runs: RunRow[] }> {
    return req(`/api/jobs/${encodeURIComponent(jobId)}/stages`);
  },

  runStage(
    jobId: string,
    stage: Exclude<StageName, 'build'>,
    args: string[] = [],
    who = getReviewer()
  ): Promise<{ run_id: string }> {
    return req(`/api/jobs/${encodeURIComponent(jobId)}/stages/${encodeURIComponent(stage)}`, {
      method: 'POST',
      body: JSON.stringify({ who, args }),
    });
  },

  cancelRun(runId: string): Promise<Record<string, unknown>> {
    return req(`/api/runs/${encodeURIComponent(runId)}/cancel`, {
      method: 'POST',
    });
  },

  getRunLog(jobId: string, runId: string, tail = 200): Promise<{ lines: string[] }> {
    return req(
      `/api/jobs/${encodeURIComponent(jobId)}/runs/${encodeURIComponent(runId)}/log?tail=${tail}`
    );
  },

  buildVersion(
    jobId: string,
    pdf = true,
    who = getReviewer()
  ): Promise<{ run_id: string; version: number }> {
    return req(`/api/jobs/${encodeURIComponent(jobId)}/build`, {
      method: 'POST',
      body: JSON.stringify({ who, pdf }),
    });
  },

  deliver(
    jobId: string,
    version: number,
    to?: string,
    who = getReviewer()
  ): Promise<{ to: string; files: string[] }> {
    return req(`/api/jobs/${encodeURIComponent(jobId)}/deliver`, {
      method: 'POST',
      body: JSON.stringify({ who, version, ...(to ? { to } : {}) }),
    });
  },

  getGate(jobId: string): Promise<GateResponse> {
    return req(`/api/jobs/${encodeURIComponent(jobId)}/gate`);
  },

  getChain(jobId: string): Promise<ChainStatus> {
    return req(`/api/jobs/${encodeURIComponent(jobId)}/chain`);
  },

  resumeChain(jobId: string, who = getReviewer()): Promise<{ resumed: boolean; stage?: string; status: ChainStatus }> {
    return req(`/api/jobs/${encodeURIComponent(jobId)}/chain/resume`, {
      method: 'POST',
      body: JSON.stringify({ who }),
    });
  },

  refreshChain(jobId: string, who = getReviewer()): Promise<{ queued: string[]; status: ChainStatus }> {
    return req(`/api/jobs/${encodeURIComponent(jobId)}/chain/refresh`, {
      method: 'POST',
      body: JSON.stringify({ who }),
    });
  },

  overrideGate(jobId: string, row: string, reason: string, who = getReviewer()): Promise<GateResponse> {
    return req(`/api/jobs/${encodeURIComponent(jobId)}/gate/override`, {
      method: 'POST',
      body: JSON.stringify({ row, reason, who }),
    });
  },

  getAudit(jobId: string): Promise<{ entries: AuditEntry[] }> {
    return req(`/api/jobs/${encodeURIComponent(jobId)}/audit`);
  },

  getIndex(jobId: string): Promise<IndexResponse> {
    return req(`/api/jobs/${encodeURIComponent(jobId)}/index`);
  },

  saveIndex(
    jobId: string,
    spec: IndexSpec,
    who = getReviewer()
  ): Promise<{ problems: string[]; anchors: unknown; chrono_lines: number }> {
    return req(`/api/jobs/${encodeURIComponent(jobId)}/index`, {
      method: 'PUT',
      body: JSON.stringify({ who, spec }),
    });
  },

  getFrontMatter(
    jobId: string
  ): Promise<{ fields: FrontMatterFields; profile: ReporterProfile | null }> {
    return req(`/api/jobs/${encodeURIComponent(jobId)}/front-matter`);
  },

  previewFrontMatter(
    fields: FrontMatterFields,
    profile?: ReporterProfile | null,
    who = getReviewer()
  ): Promise<FrontMatterPreviewResponse> {
    return req('/api/front-matter/preview', {
      method: 'POST',
      body: JSON.stringify({ who, fields, ...(profile ? { profile } : {}) }),
    });
  },

  saveFrontMatter(
    jobId: string,
    fields: FrontMatterFields,
    profile?: ReporterProfile | null,
    who = getReviewer()
  ): Promise<FrontMatterPreviewResponse> {
    return req(`/api/jobs/${encodeURIComponent(jobId)}/front-matter`, {
      method: 'PUT',
      body: JSON.stringify({ who, fields, ...(profile ? { profile } : {}) }),
    });
  },

  audioUrl(jobId: string): string {
    return `/api/jobs/${encodeURIComponent(jobId)}/audio`;
  },

  clipUrl(jobId: string, t0: number, t1: number, gain: GainMode = 'agc'): string {
    return `/api/jobs/${encodeURIComponent(jobId)}/clip?t0=${t0.toFixed(3)}&t1=${t1.toFixed(
      3
    )}&gain=${encodeURIComponent(gain)}`;
  },

  updateJob(jobId: string, patch: Record<string, unknown>, who = getReviewer()) {
    return req<Record<string, unknown>>(`/api/jobs/${encodeURIComponent(jobId)}`, {
      method: 'PATCH',
      body: JSON.stringify({ who, patch }),
    });
  },

  deleteJob(jobId: string, deleteFiles = false, who = getReviewer()) {
    return req<{ deleted: string; files_removed: boolean }>(
      `/api/jobs/${encodeURIComponent(jobId)}?who=${encodeURIComponent(who)}&delete_files=${
        deleteFiles ? 'true' : 'false'
      }`,
      { method: 'DELETE' }
    );
  },

  /** replace: swap out a recording the job already has (the engine refuses a second recording otherwise, M-7). */
  async uploadAudio(jobId: string, file: File, who = getReviewer(), replace = false) {
    const res = await fetch(
      `/api/jobs/${encodeURIComponent(jobId)}/audio?filename=${encodeURIComponent(
        file.name
      )}&who=${encodeURIComponent(who)}${replace ? '&replace=true' : ''}`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/octet-stream' },
        body: file,
      }
    );
    const data = await res.json();
    if (!res.ok) {
      throw new ApiError(res.status, data?.detail || data?.error || `HTTP ${res.status}`, data);
    }
    return data as { audio: string; bytes: number; duration_s: number | null };
  },

  async uploadAttachment(
    jobId: string,
    file: File,
    forceTranscript = false,
    who = getReviewer()
  ) {
    const res = await fetch(
      `/api/jobs/${encodeURIComponent(jobId)}/attachments?filename=${encodeURIComponent(
        file.name
      )}&who=${encodeURIComponent(who)}&force_transcript=${forceTranscript ? 'true' : 'false'}`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/octet-stream' },
        body: file,
      }
    );
    const data = await res.json();
    if (!res.ok) {
      throw new ApiError(res.status, data?.detail || data?.error || `HTTP ${res.status}`, data);
    }
    return data as {
      filename: string;
      bytes: number;
      ingested_transcript: boolean;
      extracted_names: string[];
      upgrade?: {
        turns?: number;
        labels?: Record<string, string>;
        speaker_names?: Record<string, string>;
      } | null;
    };
  },

  autoTranscribe(jobId: string, layout = 'none', who = getReviewer()) {
    return req<{ status: string; mode: string; run_id?: string; turns?: number }>(
      `/api/jobs/${encodeURIComponent(jobId)}/auto-transcribe`,
      {
        method: 'POST',
        body: JSON.stringify({ who, layout }),
      }
    );
  },

  smartCleanup(jobId: string, who = getReviewer()) {
    return req<{
      turns: number;
      labels: Record<string, string>;
      speaker_names: Record<string, string>;
    }>(`/api/jobs/${encodeURIComponent(jobId)}/smart-cleanup`, {
      method: 'POST',
      body: JSON.stringify({ who }),
    });
  },

  exportUrl(jobId: string, fmt: 'txt' | 'rtf' | 'docx' | 'pdf'): string {
    return `/api/jobs/${encodeURIComponent(jobId)}/export/${fmt}`;
  },

  getWaveform(jobId: string, bins = 96) {
    return req<{ duration_s: number | null; peaks: number[]; source: string }>(
      `/api/jobs/${encodeURIComponent(jobId)}/waveform?bins=${bins}`
    );
  },

  scanGlossary(jobId: string, extraTerms: string[] = [], who = getReviewer()) {
    return req<{ terms_checked: number; matches: number; added: number }>(
      `/api/jobs/${encodeURIComponent(jobId)}/assist/glossary-scan`,
      { method: 'POST', body: JSON.stringify({ who, extra_terms: extraTerms }) }
    );
  },

  suggestIndex(jobId: string) {
    return req<{ spec: IndexSpec; validation: IndexResponse['validation'] }>(
      `/api/jobs/${encodeURIComponent(jobId)}/index/suggest`,
      { method: 'POST' }
    );
  },

  getSpeakerRoster(jobId: string) {
    return req<{ labels: Record<string, string>; names: Record<string, string> }>(
      `/api/jobs/${encodeURIComponent(jobId)}/speakers/roster`
    );
  },

  updateSpeakerRoster(
    jobId: string,
    labels: Record<string, string>,
    names: Record<string, string>,
    who = getReviewer()
  ) {
    return req<{ labels: Record<string, string>; names: Record<string, string> }>(
      `/api/jobs/${encodeURIComponent(jobId)}/speakers/roster`,
      { method: 'PUT', body: JSON.stringify({ who, labels, names }) }
    );
  },

  batchRenameSpeakers(
    jobId: string,
    mapping: Record<string, string>,
    who = getReviewer()
  ) {
    return req<{
      labels: Record<string, string>;
      names: Record<string, string>;
      remapped: Record<string, string>;
    }>(`/api/jobs/${encodeURIComponent(jobId)}/speakers/batch-rename`, {
      method: 'POST',
      body: JSON.stringify({ who, mapping }),
    });
  },

  getComments(jobId: string) {
    return req<{ comments: CommentEntry[] }>(
      `/api/jobs/${encodeURIComponent(jobId)}/comments`
    );
  },

  addComment(
    jobId: string,
    text: string,
    pageLine?: string | null,
    role?: string,
    who = getReviewer()
  ) {
    return req<CommentEntry>(`/api/jobs/${encodeURIComponent(jobId)}/comments`, {
      method: 'POST',
      body: JSON.stringify({ who, text, page_line: pageLine ?? null, role }),
    });
  },

  getPortal(jobId: string) {
    return req<PortalPayload>(`/api/jobs/${encodeURIComponent(jobId)}/portal`);
  },

  deliverableUrl(jobId: string, version: number, filename: string): string {
    return `/api/jobs/${encodeURIComponent(jobId)}/deliverables/${version}/${encodeURIComponent(
      filename
    )}`;
  },

  getWorkspace() {
    return req<WorkspaceConfig>('/api/workspace');
  },

  updateWorkspace(patch: Partial<WorkspaceConfig>) {
    return req<WorkspaceConfig>('/api/workspace', {
      method: 'PUT',
      body: JSON.stringify(patch),
    });
  },

  getProfile(who?: string) {
    const q = who ? `?who=${encodeURIComponent(who)}` : '';
    return req<ReporterProfile>(`/api/profile${q}`);
  },

  updateProfile(patch: Partial<ReporterProfile>, who?: string) {
    const targetWho = (who ?? patch.full_name ?? getReviewer()).trim();
    return req<ReporterProfile>('/api/profile', {
      method: 'PUT',
      body: JSON.stringify({ ...patch, ...(who ? { who: targetWho } : {}) }),
    }).then((saved) => {
      if (targetWho) setScopedLocalProfile(targetWho, saved);
      return saved;
    });
  },

  listMembers() {
    return req<{ members: TeamMember[] }>('/api/members');
  },

  addMember(member: Partial<TeamMember>, who = getReviewer()) {
    return req<TeamMember>('/api/members', {
      method: 'POST',
      body: JSON.stringify({ who, ...member }),
    });
  },

  updateMember(id: string, patch: Partial<TeamMember>, who = getReviewer()) {
    return req<TeamMember>(`/api/members/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      body: JSON.stringify({ who, ...patch }),
    });
  },

  deleteMember(id: string) {
    return req<{ deleted: string }>(`/api/members/${encodeURIComponent(id)}`, {
      method: 'DELETE',
    });
  },

  listCases() {
    return req<{ cases: CaseRecord[] }>('/api/cases');
  },

  saveCase(c: Partial<CaseRecord>, who = getReviewer()) {
    return req<CaseRecord>('/api/cases', {
      method: 'POST',
      body: JSON.stringify({ who, ...c }),
    });
  },

  updateCase(id: string, patch: Partial<CaseRecord>, who = getReviewer()) {
    return req<CaseRecord>(`/api/cases/${encodeURIComponent(id)}`, {
      method: 'PATCH',
      body: JSON.stringify({ who, ...patch }),
    });
  },

  deleteCase(id: string) {
    return req<{ deleted: string }>(`/api/cases/${encodeURIComponent(id)}`, {
      method: 'DELETE',
    });
  },

  // ---- expected names for the speech recognizer (E-2)
  getExpectedNames(jobId: string): Promise<ExpectedNamesResponse> {
    return req(`/api/jobs/${encodeURIComponent(jobId)}/expected-names`);
  },
  saveExpectedNames(
    jobId: string,
    items: Array<{ id?: string; name: string; variants?: string[]; pinned?: boolean; role?: string }>,
    who = getReviewer()
  ): Promise<ExpectedNamesResponse> {
    return req(`/api/jobs/${encodeURIComponent(jobId)}/expected-names`, {
      method: 'PUT',
      body: JSON.stringify({ who, items, confirmed: true }),
    });
  },
  refreshExpectedNames(jobId: string, rerank = false, who = getReviewer()): Promise<ExpectedNamesResponse> {
    return req(`/api/jobs/${encodeURIComponent(jobId)}/expected-names/refresh`, {
      method: 'POST',
      body: JSON.stringify({ who, rerank }),
    });
  },

  // ---- the watch folder (E-1)
  getInbox(): Promise<InboxStatus> {
    return req('/api/inbox');
  },
  saveInbox(folder: string, enabled: boolean, moveProcessed = false, who = getReviewer()): Promise<InboxStatus> {
    return req('/api/inbox', {
      method: 'PUT',
      body: JSON.stringify({ who, folder, enabled, move_processed: moveProcessed }),
    });
  },
  scanInboxNow(): Promise<InboxStatus> {
    return req('/api/inbox/scan', { method: 'POST' });
  },

  applyCaseToJob(caseId: string, jobId: string, who = getReviewer()) {
    return req<{ case_id: string; expected_names: string[]; labels: Record<string, string> }>(
      `/api/cases/${encodeURIComponent(caseId)}/apply-to-job/${encodeURIComponent(jobId)}`,
      { method: 'POST', body: JSON.stringify({ who }) }
    );
  },

  getLocalDeviceFingerprint() {
    return req<{ fingerprint: string; source: string }>('/api/local/device-fingerprint');
  },
};

// ---------------------------------------------------------------------------
// Hosted Cloud Wallet, Progressive Trust & Metering Client
// ---------------------------------------------------------------------------
export const LS_CLOUD_TOKEN_KEY = 'pro_scripts.cloud_jwt';
export const LS_CLOUD_WALLET_CACHE_KEY = 'pro_scripts.cloud_wallet_cache';

export const CLOUD_API_BASE: string =
  ((import.meta as unknown as { env?: { VITE_CLOUD_API_URL?: string } }).env?.VITE_CLOUD_API_URL || '').replace(
    /\/+$/,
    ''
  );

export function getCloudToken(): string | null {
  try {
    return localStorage.getItem(LS_CLOUD_TOKEN_KEY) || null;
  } catch {
    return null;
  }
}

export function setCloudToken(token: string): void {
  try {
    localStorage.setItem(LS_CLOUD_TOKEN_KEY, token);
  } catch {
    // ignore storage errors
  }
}

export function clearCloudToken(): void {
  try {
    localStorage.removeItem(LS_CLOUD_TOKEN_KEY);
  } catch {
    // ignore storage errors
  }
}

export function saveCachedCloudWallet(who: string, balance: CloudWalletBalance): void {
  try {
    const raw = localStorage.getItem(LS_CLOUD_WALLET_CACHE_KEY);
    const map = raw ? (JSON.parse(raw) as Record<string, { balance: CloudWalletBalance; cached_at: string }>) : {};
    map[who.trim().toLowerCase()] = { balance, cached_at: new Date().toISOString() };
    localStorage.setItem(LS_CLOUD_WALLET_CACHE_KEY, JSON.stringify(map));
  } catch {
    // ignore
  }
}

export function getCachedCloudWallet(who: string): { balance: CloudWalletBalance; cached_at: string } | null {
  try {
    const raw = localStorage.getItem(LS_CLOUD_WALLET_CACHE_KEY);
    if (!raw) return null;
    const map = JSON.parse(raw) as Record<string, { balance: CloudWalletBalance; cached_at: string }>;
    return map[who.trim().toLowerCase()] || null;
  } catch {
    return null;
  }
}

async function cloudReq<T>(
  path: string,
  init: RequestInit & { idempotencyKey?: string; requireAuth?: boolean } = {}
): Promise<T> {
  const headers = new Headers(init.headers);
  if (init.body && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json');
  }
  const token = getCloudToken();
  if (token) {
    headers.set('Authorization', `Bearer ${token}`);
  } else if (init.requireAuth !== false) {
    throw new ApiError(401, 'Sign in to your VeriKat Cloud account to use hosted credits.');
  }
  if (init.idempotencyKey) {
    headers.set('Idempotency-Key', init.idempotencyKey);
  }
  const url = `${CLOUD_API_BASE}${path}`;
  const resp = await fetch(url, { ...init, headers });
  const text = await resp.text();
  let data: unknown = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = text;
  }
  if (!resp.ok) {
    const detail = data && typeof data === 'object' ? (data as { detail?: unknown }).detail : null;
    const msg =
      detail && typeof detail === 'object' && 'message' in (detail as Record<string, unknown>)
        ? String((detail as Record<string, unknown>).message)
        : typeof detail === 'string'
          ? detail
          : `${resp.status} ${resp.statusText}`;
    throw new ApiError(resp.status, msg, detail ?? data);
  }
  return data as T;
}

export const cloudApi = {
  health() {
    return cloudReq<{ service: string; status: string; env?: string; cloud_transcription?: 'off' | 'simulated' | 'live' }>('/api/cloud/health', { requireAuth: false });
  },

  async signup(payload: {
    display_name: string;
    email: string;
    password: string;
    referral_code?: string;
    device_fingerprint?: string;
  }) {
    const res = await cloudReq<CloudAuthResponse>('/api/auth/signup', {
      method: 'POST',
      body: JSON.stringify(payload),
      requireAuth: false,
    });
    setCloudToken(res.access_token);
    saveCachedCloudWallet(res.user.display_name, res.wallet);
    return res;
  },

  async login(payload: { email: string; password: string; device_fingerprint?: string }) {
    const res = await cloudReq<CloudAuthResponse>('/api/auth/login', {
      method: 'POST',
      body: JSON.stringify(payload),
      requireAuth: false,
    });
    setCloudToken(res.access_token);
    saveCachedCloudWallet(res.user.display_name, res.wallet);
    return res;
  },

  verifyStage1(payload: {
    phone: string;
    otp_code: string;
    device_fingerprint?: string;
  }) {
    return cloudReq<CloudVerifyStage1Response>('/api/auth/verify-stage-1', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  createSetupIntent() {
    return cloudReq<{ client_secret: string; stripe_customer_id: string; mode: 'stripe' | 'dev_simulated' }>(
      '/api/auth/setup-intent',
      { method: 'POST' }
    );
  },

  verifyCard(payload: {
    payment_method_id: string;
    device_fingerprint?: string;
    card_last4?: string;
    card_brand?: string;
    exp_month?: number;
    exp_year?: number;
    funding?: string;
  }) {
    return cloudReq<CloudVerifyCardResponse>('/api/auth/verify-card', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  async getBalance(whoForCache?: string) {
    const bal = await cloudReq<CloudWalletBalance>('/api/wallet/balance');
    if (whoForCache) saveCachedCloudWallet(whoForCache, bal);
    return bal;
  },

  getTransactions() {
    return cloudReq<CloudWalletTx[]>('/api/wallet/transactions');
  },

  topUp(payload: { amount_cents: number; payment_method_id: string }, idempotencyKey: string) {
    return cloudReq<CloudWalletBalance>('/api/wallet/topup', {
      method: 'POST',
      body: JSON.stringify(payload),
      idempotencyKey,
    });
  },

  reserveCloudJob(payload: { estimated_duration_s: number; rush: boolean }, idempotencyKey: string) {
    return cloudReq<CloudReserveResponse>('/api/cloud-jobs/reserve', {
      method: 'POST',
      body: JSON.stringify(payload),
      idempotencyKey,
    });
  },

  submitCloudJob(payload: { job_token: string; media_path?: string; measured_duration_s?: number; rush?: boolean }) {
    return cloudReq<CloudSubmitResponse>('/api/cloud-jobs/submit', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
  },

  settleCloudJob(payload: { job_token: string; actual_duration_s?: number }, idempotencyKey: string) {
    return cloudReq<CloudSettleResponse>('/api/cloud-jobs/settle', {
      method: 'POST',
      body: JSON.stringify(payload),
      idempotencyKey,
    });
  },

  releaseCloudJob(payload: { job_token: string; reason_code?: string }) {
    return cloudReq<{ job_token: string; status: string; released_cents: number; wallet: CloudWalletBalance }>(
      '/api/cloud-jobs/release',
      {
        method: 'POST',
        body: JSON.stringify(payload),
      }
    );
  },
};
