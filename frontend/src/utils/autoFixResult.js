import { buildComparisonRows } from './codeComparison.js';

const LANGUAGE_EXTENSIONS = {
  python: { extension: '.py', aliases: ['.pyi'] },
  javascript: { extension: '.js', aliases: ['.mjs', '.cjs', '.jsx'] },
  typescript: { extension: '.ts', aliases: ['.mts', '.cts', '.tsx'] },
  java: { extension: '.java', aliases: [] },
  c: { extension: '.c', aliases: [] },
  'c++': { extension: '.cpp', aliases: ['.cc', '.cxx', '.c++', '.hpp', '.hh', '.hxx'] },
  'c#': { extension: '.cs', aliases: ['.csx'] },
  go: { extension: '.go', aliases: [] },
  rust: { extension: '.rs', aliases: [] },
  ruby: { extension: '.rb', aliases: ['.rbw'] },
  php: { extension: '.php', aliases: [] },
  swift: { extension: '.swift', aliases: [] },
  kotlin: { extension: '.kt', aliases: ['.kts'] },
};

export function fixedCodeFilename(originalFilename, language) {
  const config = LANGUAGE_EXTENSIONS[String(language || '').trim().toLowerCase()];
  if (!config) return null;

  const name = String(originalFilename || '').split(/[\\/]/).pop() || 'code';
  const matchedExtension = name.match(/(\.[^.]+)$/)?.[1]?.toLowerCase();
  const safeExtensions = [config.extension, ...config.aliases];
  const extension = safeExtensions.includes(matchedExtension)
    ? matchedExtension
    : config.extension;
  const stem = matchedExtension && safeExtensions.includes(matchedExtension)
    ? name.slice(0, -matchedExtension.length)
    : name.replace(/\.[^.]*$/, '');
  const safeStem = [...stem]
    .map((character) => {
      const codePoint = character.charCodeAt(0);
      return /[<>:"|?*]/.test(character) || codePoint < 32 || codePoint === 127
        ? '_'
        : character;
    })
    .join('')
    .replace(/[. ]+$/g, '')
    .trim();

  return `fixed_${safeStem || 'code'}${extension}`;
}

export function isVerifiedAcceptedFix(result) {
  return Boolean(
    result
    && result.review_decision === 'accepted'
    && result.proposal_status === 'verified'
    && result.validation?.status === 'passed'
    && result.fixed_code !== result.original_code
  );
}

export function isVerifiedAcceptedProjectFile(file) {
  return Boolean(
    file
    && file.accepted === true
    && file.validation?.status === 'passed'
    && file.validation?.passed === true
  );
}

export function normalizeAutoFixResult(result, originalCode) {
  if (!result || typeof result !== 'object') {
    throw new TypeError('Auto-fix response must be an object.');
  }
  if (typeof originalCode !== 'string' || typeof result.fixed_code !== 'string') {
    throw new TypeError('Auto-fix response must contain the original and proposed source text.');
  }

  const changes = [];
  let currentChange = null;
  let previousOriginalLine = 0;
  const flushChange = () => {
    if (!currentChange) return;
    changes.push({
      line: currentChange.line,
      original: currentChange.original.join('\n'),
      fixed: currentChange.fixed.join('\n'),
      reason: 'Derived from the displayed source comparison.',
    });
    currentChange = null;
  };

  for (const row of buildComparisonRows(originalCode, result.fixed_code)) {
    if (row.kind === 'unchanged') {
      flushChange();
      previousOriginalLine = row.originalNumber;
      continue;
    }

    if (!currentChange) {
      currentChange = {
        line: row.originalNumber ?? previousOriginalLine + 1,
        original: [],
        fixed: [],
      };
    }
    if (row.original !== undefined) {
      currentChange.original.push(row.original);
      previousOriginalLine = row.originalNumber;
    }
    if (row.proposed !== undefined) currentChange.fixed.push(row.proposed);
  }
  flushChange();

  return {
    ...result,
    original_code: originalCode,
    changes,
    change_count: changes.length,
  };
}
