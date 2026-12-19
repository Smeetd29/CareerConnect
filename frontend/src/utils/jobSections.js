// Split a job description into the sections shown on the job page.
// Descriptions written as "Role Overview / Key Responsibilities / Required Skills /
// Nice to Have / Experience / Education" headings are split; anything else is
// shown as the role overview.
const HEADINGS = {
    'role overview': 'overview',
    'key responsibilities': 'responsibilities',
    'required skills': 'required',
    'nice to have': 'niceToHave',
    experience: 'experience',
    education: 'education',
};

const splitList = (text) => text.split(/,|\n/).map((s) => s.replace(/^[-•*]\s*/, '').trim()).filter(Boolean);
const bullets = (text) => text.split('\n').map((s) => s.replace(/^[-•*]\s*/, '').trim()).filter(Boolean);

export const parseJobDescription = (description = '') => {
    const raw = {};
    let current = null;
    String(description).split(/\r?\n/).forEach((line) => {
        const key = HEADINGS[line.trim().toLowerCase()];
        if (key) {
            current = key;
            raw[key] = raw[key] || [];
        } else if (current) {
            raw[current].push(line);
        }
    });
    const text = (key) => (raw[key] || []).join('\n').trim();
    if (!raw.overview && !raw.responsibilities && !raw.required) {
        return { structured: false, overview: String(description).trim(), responsibilities: [], required: [], niceToHave: [], experience: '', education: '' };
    }
    return {
        structured: true,
        overview: text('overview'),
        responsibilities: bullets(text('responsibilities')),
        required: splitList(text('required')),
        niceToHave: splitList(text('niceToHave')),
        experience: text('experience'),
        education: text('education'),
    };
};

// Short text for job cards.
export const jobSummary = (description = '') => parseJobDescription(description).overview;
