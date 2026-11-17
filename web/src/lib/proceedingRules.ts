export type FormatJurisdictionId =
  | 'texas_ufm'
  | 'federal_jcus'
  | 'california_crc'
  | 'general_other';

export type ProceedingTypeId =
  | 'court_hearing'
  | 'oral_deposition'
  | 'euo'
  | 'arbitration_admin'
  | 'recorded_media';

export interface FormatJurisdictionMeta {
  id: FormatJurisdictionId;
  label: string;
  linesPerPage: 25 | 28;
  width: number;
  border: 'box_4sided' | 'double_left_single_right' | 'vertical_margins';
  qaPeriods: boolean;
  pageNumberPos: 'top_right_outside' | 'top_right_above' | 'bottom_center';
  summary: string;
}

export interface ProceedingTypeMeta {
  id: ProceedingTypeId;
  label: string;
  coverTitle: string;
  identifierHint: string;
  allowQa: boolean;
  hasCourt: boolean;
  hasAppearances: boolean;
  summary: string;
}

export const FORMAT_JURISDICTIONS: FormatJurisdictionMeta[] = [
  {
    id: 'texas_ufm',
    label: 'Texas (UFM 55)',
    linesPerPage: 25,
    width: 56,
    border: 'box_4sided',
    qaPeriods: false,
    pageNumberPos: 'top_right_outside',
    summary: '25 lines/page · 4-sided box · Q and A (no periods) · Top-right page #',
  },
  {
    id: 'federal_jcus',
    label: 'Federal (JCUS)',
    linesPerPage: 25,
    width: 58,
    border: 'double_left_single_right',
    qaPeriods: true,
    pageNumberPos: 'top_right_above',
    summary: '25 lines/page · Double-left/single-right rules · Q. and A. · Top-right page #',
  },
  {
    id: 'california_crc',
    label: 'California (CRC 28-Line)',
    linesPerPage: 28,
    width: 58,
    border: 'vertical_margins',
    qaPeriods: true,
    pageNumberPos: 'bottom_center',
    summary: '28 lines/page · Vertical margin rules · Q. and A. · Bottom-center page #',
  },
  {
    id: 'general_other',
    label: 'General / Other State',
    linesPerPage: 25,
    width: 58,
    border: 'double_left_single_right',
    qaPeriods: true,
    pageNumberPos: 'top_right_above',
    summary: '25 lines/page · Double-left/single-right rules · Q. and A. · Top-right page #',
  },
];

export const PROCEEDING_TYPES: ProceedingTypeMeta[] = [
  {
    id: 'court_hearing',
    label: 'Court Hearing / Trial',
    coverTitle: "REPORTER'S RECORD / TRANSCRIPT OF PROCEEDINGS",
    identifierHint: 'Cause No. + Court / County',
    allowQa: true,
    hasCourt: true,
    hasAppearances: true,
    summary: 'Appearances, Chronological & Exhibit Indexes, P-R-O-C-E-E-D-I-N-G-S:, CSR Cert & Disclosure',
  },
  {
    id: 'oral_deposition',
    label: 'Oral Deposition',
    coverTitle: 'ORAL DEPOSITION OF [WITNESS]',
    identifierHint: 'Cause No. · Taken Pursuant to Notice',
    allowQa: true,
    hasCourt: true,
    hasAppearances: true,
    summary: 'Appearances + Also Present, Exam Index, Witness Signature / Errata & Rule 203 Cert',
  },
  {
    id: 'euo',
    label: 'Examination Under Oath (EUO)',
    coverTitle: 'EXAMINATION UNDER OATH OF [WITNESS]',
    identifierHint: 'Claim No., Policy No., Date of Loss',
    allowQa: true,
    hasCourt: false,
    hasAppearances: true,
    summary: 'Appearances, Exam & Exhibit Index, Witness Sworn, Signature/Errata & Notary Cert',
  },
  {
    id: 'arbitration_admin',
    label: 'Arbitration / Admin Hearing',
    coverTitle: 'TRANSCRIPT OF PROCEEDINGS',
    identifierHint: 'Docket / Agency No.',
    allowQa: true,
    hasCourt: false,
    hasAppearances: true,
    summary: 'Appearances, Index, Arbitrator + Q/A, Reporter/Transcriber Certificate',
  },
  {
    id: 'recorded_media',
    label: 'Recorded Media / Bodycam / 911',
    coverTitle: 'TRANSCRIPT OF RECORDED AUDIO/VIDEO',
    identifierHint: 'File / Incident No. + Source Device',
    allowQa: false,
    hasCourt: false,
    hasAppearances: false,
    summary: 'No Appearances/Index · (Beginning of recording) · Colloquy only · Accuracy Cert',
  },
];

export function getFormatJurisdictionMeta(id?: string | null): FormatJurisdictionMeta {
  return (
    FORMAT_JURISDICTIONS.find((j) => j.id === id) ?? FORMAT_JURISDICTIONS[0]
  );
}

export function getProceedingTypeMeta(id?: string | null): ProceedingTypeMeta {
  return (
    PROCEEDING_TYPES.find((p) => p.id === id) ?? PROCEEDING_TYPES[0]
  );
}

const LS_FORMAT_JUR_KEY = 'pro_scripts.default_formatting_jurisdiction';

export function getDefaultFormattingJurisdiction(): FormatJurisdictionId {
  try {
    const raw = localStorage.getItem(LS_FORMAT_JUR_KEY);
    if (raw && FORMAT_JURISDICTIONS.some((j) => j.id === raw)) {
      return raw as FormatJurisdictionId;
    }
  } catch {
    // ignore storage errors
  }
  return 'texas_ufm';
}

export function setDefaultFormattingJurisdiction(id: FormatJurisdictionId): void {
  try {
    localStorage.setItem(LS_FORMAT_JUR_KEY, id);
  } catch {
    // ignore storage errors
  }
}
