export interface ChangelogSection {
  category: string;
  items: string[];
}

export interface ChangelogRelease {
  dateLabel: string;
  isoDate: string;
  commitNote: string;
  sections: ChangelogSection[];
}

function sanitizeLine(raw: string): string {
  return raw
    .replace(/\u2014/g, ' - ')
    .replace(/`([^`]+)`/g, '$1')
    .replace(/\s*\(#\d+\)\s*$/g, '')
    .replace(/github/gi, 'source')
    .trim();
}

export function parseChangelog(markdown: string): ChangelogRelease[] {
  const releases: ChangelogRelease[] = [];
  let currentRelease: ChangelogRelease | null = null;
  let currentSection: ChangelogSection | null = null;

  for (const rawLine of markdown.split(/\r?\n/)) {
    const line = rawLine.trim();
    if (!line) continue;

    if (line.startsWith('## ')) {
      const heading = line.slice(3).trim();
      const dateMatch = heading.match(/^(\d{4}-\d{2}-\d{2})\s*(?:\((.+)\))?/);
      const isoDate = dateMatch ? dateMatch[1] : heading;
      const commitNote = dateMatch && dateMatch[2] ? sanitizeLine(dateMatch[2]) : '';
      let dateLabel = isoDate;
      if (/^\d{4}-\d{2}-\d{2}$/.test(isoDate)) {
        const parsed = new Date(`${isoDate}T12:00:00Z`);
        if (!Number.isNaN(parsed.getTime())) {
          dateLabel = parsed.toLocaleDateString('en-US', {
            month: 'short',
            day: 'numeric',
            year: 'numeric',
            timeZone: 'UTC',
          });
        }
      }
      currentRelease = { dateLabel, isoDate, commitNote, sections: [] };
      releases.push(currentRelease);
      currentSection = null;
      continue;
    }

    if (line.startsWith('### ') && currentRelease) {
      const cat = sanitizeLine(line.slice(4));
      currentSection = { category: cat, items: [] };
      currentRelease.sections.push(currentSection);
      continue;
    }

    if (line.startsWith('- ') && currentRelease) {
      if (!currentSection) {
        currentSection = { category: 'Updates', items: [] };
        currentRelease.sections.push(currentSection);
      }
      const cleaned = sanitizeLine(line.slice(2));
      if (cleaned) {
        currentSection.items.push(cleaned);
      }
    }
  }

  return releases.filter((r) => r.sections.some((s) => s.items.length > 0));
}
