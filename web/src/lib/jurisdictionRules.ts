export type JurisdictionId =
  | 'texas'
  | 'federal'
  | 'california'
  | 'florida'
  | 'new_york'
  | 'custom';

export interface JurisdictionMeta {
  id: JurisdictionId;
  label: string;
  shortCode: string;
  fullName: string;
  referenceNote: string;
}

export interface StatutoryRule {
  id: string;
  name: string;
  cite: string;
  days: number;
  description: string;
  category: 'Criminal' | 'Civil / Family' | 'Appellate' | 'Turnaround' | 'Custom';
  isUniversal?: boolean;
  isCustom?: boolean;
}

export const LS_JURISDICTION_KEY = 'pro_scripts.jurisdiction';
export const LS_CUSTOM_RULES_KEY = 'pro_scripts.custom_rules';

export const JURISDICTIONS: JurisdictionMeta[] = [
  {
    id: 'texas',
    label: 'Texas (TRAP)',
    shortCode: 'TRAP',
    fullName: 'Texas Rules of Appellate Procedure',
    referenceNote:
      'Under the Texas Rules of Appellate Procedure (TRAP), reporter record filing deadlines are strictly enforced by the Court of Appeals. Missing a deadline without an approved extension motion subjects the official court reporter to contempt proceedings.',
  },
  {
    id: 'federal',
    label: 'Federal (FRAP)',
    shortCode: 'FRAP',
    fullName: 'Federal Rules of Appellate Procedure',
    referenceNote:
      'Under the Federal Rules of Appellate Procedure (FRAP 10 & 11) and Circuit Judicial Council reporter management plans, transcripts ordered by counsel or CJA must be completed and filed with the District Clerk within 30 days unless the Circuit grants an extension.',
  },
  {
    id: 'california',
    label: 'California (CRC)',
    shortCode: 'CRC',
    fullName: 'California Rules of Court (Appellate Division)',
    referenceNote:
      'Under the California Rules of Court (Title 8), official reporters must prepare, certify, and deliver the primary reporter’s transcript to the superior court clerk within the statutory window or file a timely written application for extension.',
  },
  {
    id: 'florida',
    label: 'Florida (Fla. R. App. P.)',
    shortCode: 'Fla. R. App. P.',
    fullName: 'Florida Rules of Appellate Procedure',
    referenceNote:
      'Under the Florida Rules of Appellate Procedure (Rule 9.200 & 9.140), court reporters must transcribe and serve designated proceedings within 30 days in civil appeals (50 days in standard criminal appeals) from service of the designation.',
  },
  {
    id: 'new_york',
    label: 'New York (CPLR)',
    shortCode: 'CPLR',
    fullName: 'New York CPLR & Uniform Appellate Rules',
    referenceNote:
      'Under New York CPLR 5525 and the Uniform Civil Rules of the Appellate Division (22 NYCRR 1250), transcripts must be delivered promptly after request and settled/certified for the record on appeal within statutory perfection schedules.',
  },
  {
    id: 'custom',
    label: 'General / Custom',
    shortCode: 'Custom',
    fullName: 'General Court Reporting & Custom Rules',
    referenceNote:
      'Universal court-reporting turnaround schedules paired with your own saved state, county, or local standing-order filing rules.',
  },
];

export const UNIVERSAL_RULES: StatutoryRule[] = [
  {
    id: 'univ_14_standard',
    name: '14-Day Standard Turnaround',
    cite: 'Universal Practice Schedule',
    days: 14,
    description:
      'Standard 14-day scoping, proofreading, and clean transcript delivery schedule from hearing or raw audio ingestion.',
    category: 'Turnaround',
    isUniversal: true,
  },
  {
    id: 'univ_expedited',
    name: 'Expedited / Rush Turnaround',
    cite: 'Universal Expedited Schedule',
    days: 7,
    description:
      'Priority 7-day expedited transcript completion for urgent motions, TRO hearings, or rush counsel requests.',
    category: 'Turnaround',
    isUniversal: true,
  },
];

const JURISDICTION_RULES: Record<JurisdictionId, StatutoryRule[]> = {
  texas: [
    {
      id: 'trap_35_1_b',
      name: 'Accelerated Appeal (Parental Termination / Juvenile)',
      cite: 'Tex. R. App. P. 35.1(b)',
      days: 10,
      description:
        'Reporter record is due within 10 days after notice of appeal is filed. Strict priority.',
      category: 'Civil / Family',
    },
    {
      id: 'trap_35_1_a',
      name: 'Standard Notice of Appeal (Ordinary Record)',
      cite: 'Tex. R. App. P. 35.1(a)',
      days: 30,
      description:
        'Reporter record is due within 30 days after notice of appeal is filed, or 60 days if motion for new trial filed.',
      category: 'Civil / Family',
    },
    {
      id: 'trap_35_1_c',
      name: 'Capital Murder / Death Penalty Record',
      cite: 'Tex. R. App. P. 35.1(c)',
      days: 120,
      description:
        'Reporter record is due within 120 days after date sentence is pronounced in open court.',
      category: 'Criminal',
    },
    {
      id: 'trap_34_6_ext',
      name: 'Appellate Extension Grant (30-Day Extension)',
      cite: 'Tex. R. App. P. 34.6(e)(1)',
      days: 30,
      description:
        'Motion for extension granted by the appellate court giving 30 additional days.',
      category: 'Appellate',
    },
  ],
  federal: [
    {
      id: 'frap_10_b',
      name: 'Appellant Transcript Order & Acknowledgment Window',
      cite: 'Fed. R. App. P. 10(b)(1)',
      days: 14,
      description:
        'Counsel must order the transcript within 14 days of filing the notice of appeal; reporter acknowledges receipt and fee arrangement.',
      category: 'Appellate',
    },
    {
      id: 'frap_11_b',
      name: "Standard Reporter's Transcript Completion",
      cite: 'Fed. R. App. P. 11(b)(1)(B)',
      days: 30,
      description:
        'Transcript must be completed and filed with the District Clerk within 30 days of receipt of the order and financial arrangement.',
      category: 'Appellate',
    },
    {
      id: 'frap_expedited_criminal',
      name: 'Criminal / Sentencing Expedited Appeal',
      cite: 'FRAP 11(b) / CJA Plan',
      days: 20,
      description:
        'Expedited reporter preparation window commonly enforced under circuit criminal and CJA appeal scheduling orders.',
      category: 'Criminal',
    },
  ],
  california: [
    {
      id: 'crc_8_416',
      name: 'Juvenile Dependency / Fast-Track Appeal',
      cite: 'Cal. Rules of Court, rule 8.416(e)',
      days: 20,
      description:
        'Accelerated reporter’s transcript preparation in juvenile dependency and parental-rights appeals.',
      category: 'Civil / Family',
    },
    {
      id: 'crc_8_336',
      name: 'Felony Criminal Appeal Transcript',
      cite: 'Cal. Rules of Court, rule 8.336(d)',
      days: 20,
      description:
        'Reporter must prepare and certify the original criminal appeal transcript within 20 days after notice of appeal (unless extended).',
      category: 'Criminal',
    },
    {
      id: 'crc_8_130',
      name: 'Unlimited Civil Appeal Transcript',
      cite: 'Cal. Rules of Court, rule 8.130(f)',
      days: 30,
      description:
        'Reporter must complete and file the designated civil transcript within 30 days after receiving the clerk’s notice of deposit.',
      category: 'Civil / Family',
    },
  ],
  florida: [
    {
      id: 'fl_9_146',
      name: 'Juvenile Dependency / Termination Appeal',
      cite: 'Fla. R. App. P. 9.146',
      days: 20,
      description:
        'Priority expedited transcription deadline for dependency and termination of parental rights proceedings.',
      category: 'Civil / Family',
    },
    {
      id: 'fl_9_200',
      name: 'Civil Transcript Preparation & Service',
      cite: 'Fla. R. App. P. 9.200(b)(2)',
      days: 30,
      description:
        'Reporter must transcribe and deliver designated civil proceedings within 30 days of service of the designation.',
      category: 'Civil / Family',
    },
    {
      id: 'fl_9_140',
      name: 'Standard Criminal Appeal Transcript',
      cite: 'Fla. R. App. P. 9.140(f)',
      days: 50,
      description:
        'Court reporter must prepare and file designated criminal appeal transcripts within 50 days of filing the notice of appeal.',
      category: 'Criminal',
    },
  ],
  new_york: [
    {
      id: 'ny_cplr_5525',
      name: 'Transcript Preparation & Settlement Delivery',
      cite: 'NY CPLR 5525(a)–(c)',
      days: 30,
      description:
        'Standard preparation and service window for certified hearing or trial minutes prior to appellant settlement under CPLR 5525.',
      category: 'Civil / Family',
    },
    {
      id: 'ny_cpl_460',
      name: 'Criminal Appeal Stenographic Minutes',
      cite: 'NY CPL 460.70',
      days: 30,
      description:
        'Filing of certified minutes with the criminal court clerk following notice of appeal and transcript request.',
      category: 'Criminal',
    },
    {
      id: 'ny_22nycrr_1250',
      name: 'Appellate Division Record Schedule',
      cite: '22 NYCRR 1250.9',
      days: 60,
      description:
        'Target completion window supporting full record settlement within New York Appellate Division perfection limits.',
      category: 'Appellate',
    },
  ],
  custom: [
    {
      id: 'gen_10_priority',
      name: '10-Day Priority / Accelerated Filing',
      cite: 'General Statutory Schedule',
      days: 10,
      description: 'Priority 10-day filing schedule for accelerated hearings or interlocutory orders.',
      category: 'Appellate',
    },
    {
      id: 'gen_30_standard',
      name: '30-Day Standard Court Filing',
      cite: 'General Statutory Schedule',
      days: 30,
      description: 'Standard 30-day court record completion window from order or notice of appeal.',
      category: 'Appellate',
    },
  ],
};

function emitJurisdictionChanged(): void {
  if (typeof window !== 'undefined' && typeof window.dispatchEvent === 'function') {
    window.dispatchEvent(new CustomEvent('ps-jurisdiction-updated'));
  }
}

export function getActiveJurisdiction(): JurisdictionId {
  try {
    const raw = localStorage.getItem(LS_JURISDICTION_KEY);
    if (raw && JURISDICTIONS.some((j) => j.id === raw)) {
      return raw as JurisdictionId;
    }
  } catch {
    // ignore
  }
  return 'texas';
}

export function setActiveJurisdiction(id: JurisdictionId): void {
  try {
    localStorage.setItem(LS_JURISDICTION_KEY, id);
  } catch {
    // ignore
  }
  emitJurisdictionChanged();
}

export function getJurisdictionMeta(id: JurisdictionId): JurisdictionMeta {
  return JURISDICTIONS.find((j) => j.id === id) ?? JURISDICTIONS[0];
}

export function getCustomRules(): StatutoryRule[] {
  try {
    const raw = localStorage.getItem(LS_CUSTOM_RULES_KEY);
    const parsed = raw ? (JSON.parse(raw) as unknown) : [];
    if (!Array.isArray(parsed)) return [];
    return parsed
      .filter(
        (r): r is StatutoryRule =>
          Boolean(r) &&
          typeof r === 'object' &&
          typeof (r as StatutoryRule).id === 'string' &&
          typeof (r as StatutoryRule).name === 'string' &&
          typeof (r as StatutoryRule).days === 'number'
      )
      .map((r) => ({ ...r, isCustom: true }));
  } catch {
    return [];
  }
}

export function saveCustomRule(input: {
  name: string;
  cite: string;
  days: number;
  description?: string;
}): StatutoryRule {
  const cleanDays = Math.max(1, Math.min(730, Math.round(Number(input.days) || 14)));
  const rule: StatutoryRule = {
    id: `custom_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
    name: input.name.trim() || `${cleanDays}-Day Custom Rule`,
    cite: input.cite.trim() || 'Custom / Local Rule',
    days: cleanDays,
    description:
      (input.description || '').trim() ||
      `Custom court or client turnaround schedule (${cleanDays} calendar days).`,
    category: 'Custom',
    isCustom: true,
  };
  const next = [rule, ...getCustomRules()];
  try {
    localStorage.setItem(LS_CUSTOM_RULES_KEY, JSON.stringify(next));
  } catch {
    // ignore
  }
  emitJurisdictionChanged();
  return rule;
}

export function deleteCustomRule(id: string): void {
  const next = getCustomRules().filter((r) => r.id !== id);
  try {
    localStorage.setItem(LS_CUSTOM_RULES_KEY, JSON.stringify(next));
  } catch {
    // ignore
  }
  emitJurisdictionChanged();
}

export function getRulesForJurisdiction(jurId: JurisdictionId): StatutoryRule[] {
  const stateRules = JURISDICTION_RULES[jurId] ?? JURISDICTION_RULES.texas;
  const customRules = getCustomRules();
  return [...stateRules, ...UNIVERSAL_RULES, ...customRules];
}
