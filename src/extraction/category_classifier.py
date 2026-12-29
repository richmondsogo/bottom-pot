"""Zero-cost deterministic role category and seniority classifier.

Classifies postings strictly from title, department, and employment type so
feed tabs (Engineering, Data & AI, Design, Product, Operations, Marketing &
Sales, Finance, Intern / Junior) achieve near-100% coverage without LLM calls.
"""

from __future__ import annotations

import re

CATEGORIES: tuple[str, ...] = (
    "engineering",
    "data_ai",
    "design",
    "product",
    "operations",
    "marketing_sales",
    "finance",
    "other",
)

SENIORITIES: tuple[str, ...] = (
    "intern",
    "junior",
    "mid",
    "senior",
    "lead_staff",
    "manager_exec",
)

_INTERN_RE = re.compile(
    r"\b(?:intern|internship|co-?op|trainee|apprentice|nysc|siwes|industrial\s+training|"
    r"working\s+student|stagiaire|werkstudent|praktikant)\b",
    re.IGNORECASE,
)
_JUNIOR_RE = re.compile(
    r"\b(?:junior|jr\.?|entry[\s-]*level|new\s+grad(?:uate)?|graduate\s+(?:engineer|developer|"
    r"analyst|programme|program|role|scheme)|early\s+career|associate\s+(?:software|engineer|"
    r"developer|designer|product|analyst)|(?:engineer|developer|swe)\s+(?:i|1)(?!\d|\s*\+))\b",
    re.IGNORECASE,
)
_EXEC_MANAGER_RE = re.compile(
    r"\b(?:chief\s+\w+\s+officer|\b(?:cto|cfo|coo|ceo|cpo|cmo|ciso|vp|svp|evp)\b|"
    r"vice\s+president|head\s+of|director\b|general\s+manager|country\s+manager|"
    r"engineering\s+manager|product\s+manager\s*,\s*director|managing\s+director|"
    r"\b(?:em|gm)\b)\b",
    re.IGNORECASE,
)
_LEAD_STAFF_RE = re.compile(
    r"\b(?:staff\b|principal\b|distinguished\b|fellow\b|architect\b|tech(?:nical)?\s+lead|"
    r"team\s+lead|lead\s+(?:engineer|developer|designer|analyst|scientist|product|qa|devops|sre|"
    r"security|data|researcher)|founding\s+(?:engineer|designer|developer))\b",
    re.IGNORECASE,
)
_SENIOR_RE = re.compile(
    r"\b(?:senior|sr\.?|snr\.?|iii|3\b|iv|expert|specialist\s+iii)\b",
    re.IGNORECASE,
)

# Order matters: more specific technical families before generic ops/manager keywords.
_DATA_AI_RE = re.compile(
    r"\b(?:data\s+(?:scientist|engineer|analyst|analytics|platform|architect|lead)|"
    r"machine\s+learning|ml\s+engineer|ai\s+(?:engineer|researcher|scientist|specialist|lead|systems)|"
    r"applied\s+scientist|research\s+scientist|nlp|computer\s+vision|llm|deep\s+learning|"
    r"analytics\s+engineer|business\s+intelligence|bi\s+(?:analyst|developer|engineer)|"
    r"quant(?:itative)?\s+(?:researcher|developer|analyst)|mlops|statistician)\b",
    re.IGNORECASE,
)
_DESIGN_RE = re.compile(
    r"\b(?:product\s+designer|ux|ui/ux|ui\s+designer|user\s+experience|user\s+interface|"
    r"visual\s+designer|brand\s+designer|graphic\s+designer|interaction\s+designer|"
    r"motion\s+designer|design\s+(?:lead|systems?|director|manager)|"
    r"creative\s+director|illustrator|content\s+designer|ux\s+researcher)\b",
    re.IGNORECASE,
)
_HARDWARE_DESIGN_ENG_RE = re.compile(
    r"\b(?:data\s+center|hardware|electrical|mechanical|civil|structural|thermal|"
    r"pcb|asic|rtl|silicon|chip|circuit|rf|optical|cad|network|cloud|infrastructure|"
    r"manufacturing|process|plant|industrial|packaging|embedded|firmware|acoustic|"
    r"piping|power)\s+design\s+engineer\b",
    re.IGNORECASE,
)
_UI_DESIGN_ENG_RE = re.compile(r"\bdesign\s+engineer\b", re.IGNORECASE)
_PRODUCT_RE = re.compile(
    r"\b(?:product\s+(?:manager|owner|lead|director|head|vp|specialist|analyst|ops|operations)|"
    r"group\s+product|technical\s+product|associate\s+product|\bapm\b|\bpm\b|"
    r"project\s+manager|program\s+manager|scrum\s+master|delivery\s+manager|agile\s+coach)\b",
    re.IGNORECASE,
)
_ENGINEERING_RE = re.compile(
    r"\b(?:software|developer|engineer|engineering|frontend|front[\s-]end|backend|back[\s-]end|"
    r"full[\s-]*stack|mobile|android|ios|swift|kotlin|flutter|react|vue|angular|node\.?js|"
    r"python|golang|\bgo\b|rust|java\b|typescript|javascript|php|laravel|django|rails|ruby|"
    r"dotnet|\.net|c\+\+|c#|embedded|firmware|devops|sre|site\s+reliability|platform\s+engineer|"
    r"infrastructure|cloud|kubernetes|aws|gcp|azure|security\s+engineer|appsec|infosec|"
    r"cybersecurity|penetration\s+test|qa\b|quality\s+assurance|sdet|test\s+engineer|"
    r"automation\s+engineer|solutions?\s+architect|solutions?\s+engineer|forward[\s-]*deployed|"
    r"systems?\s+engineer|network\s+engineer|database\s+admin|\bdba\b|web\s+developer|"
    r"technical\s+support\s+engineer|blockchain|solidity|smart\s+contract|\bswe\b|"
    r"it\s+(?:support|engineer|administrator|specialist|manager|analyst))\b",
    re.IGNORECASE,
)
_FINANCE_RE = re.compile(
    r"\b(?:accountant|accounting|finance|financial|audit(?:or)?|tax\b|treasury|payroll|"
    r"controller|bookkeeper|billing|accounts?\s+(?:payable|receivable)|fp&a|credit\s+risk|"
    r"risk\s+analyst|actuar(?:y|ial)|underwriter|compliance|legal\s+counsel|lawyer|attorney|"
    r"investment\s+analyst|economist)\b",
    re.IGNORECASE,
)
_MARKETING_SALES_RE = re.compile(
    r"\b(?:marketing|growth|seo\b|sem\b|social\s+media|content\s+(?:writer|strategist|manager|"
    r"creator|lead)|copywriter|brand\s+manager|communications|pr\s+manager|public\s+relations|"
    r"sales|account\s+executive|\bae\b|\bsdr\b|\bbdr\b|business\s+development|partnerships|"
    r"demand\s+gen|customer\s+success|revenue\s+ops|revops|community\s+manager|"
    r"performance\s+marketing|paid\s+media|digital\s+marketing|media\s+buy)\b",
    re.IGNORECASE,
)
_OPERATIONS_RE = re.compile(
    r"\b(?:operations|\bops\b|supply\s+chain|logistics|procurement|inventory|warehouse|"
    r"fleet|facilities|workplaces?|human\s+resources|\bhr\b|people\s+(?:ops|operations|partner)|"
    r"recruiter|recruiting|talent\s+acquisition|office\s+manager|executive\s+assistant|"
    r"admin(?:istrative)?\s+assistant|customer\s+(?:support|service|care|experience)|"
    r"helpdesk|support\s+specialist|reconciliation|fraud\s+analyst|trust\s+&\s+safety|"
    r"strategy|chief\s+of\s+staff|business\s+analyst|business\s+operations)\b",
    re.IGNORECASE,
)

# Non-tech department/title guard so physical lab/driver/cleaner roles don't misclassify as tech engineering.
_NON_TECH_ENG_GUARD_RE = re.compile(
    r"\b(?:civil|mechanical|electrical|chemical|structural|petroleum|drilling|hvac|plumbing|"
    r"welder|driver|chauffeur|chef|cook|nurse|doctor|pharmacist|dentist|lab(?:oratory)?\s+tech|"
    r"contr[oô]leur\s+technique|m[eé]canicien|t[eé]cnico\s+de\s+laboratorio|"
    r"preparador\s+de\s+muestras|auxiliar\s+de\s+inspecci|sales\s+engineer|field\s+service|"
    r"automotive|automobile|marine|mining|plant\s+engineer|maintenance\s+tech)\b",
    re.IGNORECASE,
)

_TECH_DEPT_MAP: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(?:data|analytics|ai|ml|machine\s+learning|science)\b", re.I), "data_ai"),
    (re.compile(r"\b(?:design|ux|creative|brand)\b", re.I), "design"),
    (re.compile(r"\b(?:product|project|program)\b", re.I), "product"),
    (re.compile(r"\b(?:engineering|software|technology|tech|devops|security|qa|it)\b", re.I), "engineering"),
    (re.compile(r"\b(?:finance|accounting|legal|compliance|risk)\b", re.I), "finance"),
    (re.compile(r"\b(?:marketing|sales|growth|revenue|communications|business\s+dev)\b", re.I), "marketing_sales"),
    (re.compile(r"\b(?:operations|people|hr|talent|recruiting|support|customer|admin)\b", re.I), "operations"),
)


def classify_category(title: str | None, department: str | None = None) -> str:
    """Return one canonical role category string for feed filtering and analytics."""
    t = (title or "").strip()
    d = (department or "").strip()
    if t:
        if _DATA_AI_RE.search(t):
            return "data_ai"
        if _DESIGN_RE.search(t) or (
            _UI_DESIGN_ENG_RE.search(t) and not _HARDWARE_DESIGN_ENG_RE.search(t)
        ):
            return "design"
        if _PRODUCT_RE.search(t) and not re.search(r"\bproduct\s+engineer\b", t, re.I):
            return "product"
        if _ENGINEERING_RE.search(t) and not _NON_TECH_ENG_GUARD_RE.search(t):
            return "engineering"
        if _FINANCE_RE.search(t):
            return "finance"
        if _MARKETING_SALES_RE.search(t):
            return "marketing_sales"
        if _OPERATIONS_RE.search(t):
            return "operations"
    if d:
        for pat, cat in _TECH_DEPT_MAP:
            if pat.search(d):
                return cat
    return "other"


def classify_seniority(
    title: str | None,
    employment_type: str | None = None,
) -> str:
    """Return one canonical seniority level string from title and employment type."""
    t = (title or "").strip()
    et = (employment_type or "").strip().lower().replace("-", "_")
    if et == "internship" or _INTERN_RE.search(t):
        return "intern"
    if _JUNIOR_RE.search(t):
        return "junior"
    if _EXEC_MANAGER_RE.search(t) and not re.search(r"\b(?:product|project|program|account|marketing|community|brand)\s+manager\b", t, re.I):
        return "manager_exec"
    if _LEAD_STAFF_RE.search(t):
        return "lead_staff"
    if _SENIOR_RE.search(t):
        return "senior"
    return "mid"


def classify_job_category_and_seniority(
    title: str | None,
    department: str | None = None,
    employment_type: str | None = None,
) -> tuple[str, str]:
    """Return ``(category, seniority)`` deterministically for zero cost."""
    return (
        classify_category(title, department=department),
        classify_seniority(title, employment_type=employment_type),
    )


def is_tech_or_remote_signal(
    title: str | None,
    location: str | None = None,
    work_model: str | None = None,
    department: str | None = None,
) -> bool:
    """Return True when a posting represents tech/digital/product/design/data/remote/Africa value."""
    cat = classify_category(title, department=department)
    if cat in ("engineering", "data_ai", "design", "product"):
        return True
    wm = (work_model or "").strip().lower()
    loc = (location or "").strip().lower()
    if wm == "remote" or "remote" in loc or "anywhere" in loc or "worldwide" in loc:
        return True
    if any(tok in loc for tok in ("nigeria", "lagos", "abuja", "kenya", "nairobi", "ghana", "accra", "south africa", "cape town", "johannesburg", "africa", "emea")):
        return True
    return False
