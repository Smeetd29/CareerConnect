import { useState, useEffect, useRef, useCallback } from 'react';
import api from '../../axios';
import { Search, MapPin, IndianRupee, Filter, Briefcase, ChevronRight, Loader2, Bookmark, ClipboardList } from 'lucide-react';
import { Link } from 'react-router-dom';
import { jobSummary } from '../../utils/jobSections';

const WORK_MODES = [
    { value: 'Remote', label: 'Remote' },
    { value: 'Hybrid', label: 'Hybrid' },
    { value: 'Onsite', label: 'On-site' },
];
const JOB_TYPES = [
    { value: 'Full Time', label: 'Full-time' },
    { value: 'Part Time', label: 'Part-time' },
    { value: 'Contract', label: 'Contract' },
    { value: 'Freelance', label: 'Freelance' },
];
// Minimum monthly pay steps for the slider (job pay is stored per month).
const SALARY_STEPS = [
    { value: 0, label: 'Any' },
    { value: 10000, label: '₹10k' },
    { value: 30000, label: '₹30k' },
    { value: 50000, label: '₹50k' },
    { value: 75000, label: '₹75k' },
    { value: 100000, label: '₹100k+' },
];
const workModeLabel = (value) => WORK_MODES.find((m) => m.value === value)?.label || value || 'On-site';
const PAY_PERIOD = { Monthly: '/ mo', Weekly: '/ week', Hourly: '/ hr', 'One-time': 'one-time' };
const formatPay = (job) => {
    const amount = Number(job.pay_amount);
    if (!amount) return 'Not disclosed';
    return `${amount.toLocaleString('en-IN', { maximumFractionDigits: 0 })} ${PAY_PERIOD[job.pay_mode] || ''}`.trim();
};
const EMPTY_FILTERS = { category: '', location_types: [], job_types: [], salary_step: 0 };

const Chip = ({ active, onClick, children }) => (
    <button
        type="button"
        onClick={onClick}
        aria-pressed={active}
        className={`px-3 py-1.5 rounded-full text-sm font-medium border transition-colors ${active
            ? 'bg-primary-50 border-primary-500 text-primary-700 shadow-sm'
            : 'bg-white border-slate-200 text-slate-700 hover:border-slate-300 hover:bg-slate-50'}`}
    >
        {children}
    </button>
);

const FilterGroup = ({ title, children }) => (
    <div>
        <p className="text-sm font-semibold text-slate-800 mb-2">{title}</p>
        <div className="flex flex-wrap gap-2">{children}</div>
    </div>
);

const CandidateDashboard = () => {
    const [jobs, setJobs] = useState([]);
    const [loading, setLoading] = useState(true);
    const [search, setSearch] = useState('');
    const [filters, setFilters] = useState(EMPTY_FILTERS);
    const [categories, setCategories] = useState([]);
    const [viewMode, setViewMode] = useState('explore');
    const [savedJobs, setSavedJobs] = useState([]);
    const savedMap = useRef({});
    const [applications, setApplications] = useState([]);

    const fetchJobs = useCallback(async () => {
        setLoading(true);
        try {
            const params = new URLSearchParams();
            if (search) params.append('search', search);
            if (filters.category) params.append('category', filters.category);
            if (filters.location_types.length) params.append('location_type', filters.location_types.join(','));
            if (filters.job_types.length) params.append('job_type', filters.job_types.join(','));
            if (SALARY_STEPS[filters.salary_step].value) params.append('min_pay', SALARY_STEPS[filters.salary_step].value);

            const response = await api.get(`/api/jobs/?${params.toString()}`);
            const jobData = response.data.results || response.data;
            const list = Array.isArray(jobData) ? jobData : [];
            if (Object.keys(savedMap.current).length) {
                setJobs(list.map(j => ({ ...j, is_saved: !!savedMap.current[j.id] })));
            } else {
                setJobs(list);
            }
        } catch (error) {
            console.error('Failed to fetch jobs', error);
            setJobs([]);
        } finally {
            setLoading(false);
        }
    }, [search, filters]);

    useEffect(() => {
        const timeout = setTimeout(fetchJobs, 300);
        return () => clearTimeout(timeout);
    }, [fetchJobs]);

    useEffect(() => {
        api.get('/api/jobs/categories/')
            .then((res) => setCategories(Array.isArray(res.data) ? res.data : []))
            .catch(() => setCategories([]));
    }, []);

    const toggleChip = (key, value) => setFilters((prev) => ({
        ...prev,
        [key]: prev[key].includes(value) ? prev[key].filter((v) => v !== value) : [...prev[key], value],
    }));
    const activeFilterCount = filters.location_types.length + filters.job_types.length
        + (filters.category ? 1 : 0) + (filters.salary_step ? 1 : 0);

    useEffect(() => {
        const fetchSavedJobsOnMount = async () => {
            try {
                const res = await api.get('/api/saved-jobs/');
                const data = res.data.results || res.data || [];
                setSavedJobs(data);
                const map = {};
                data.forEach(s => {
                    const job = s.job || s.job_details;
                    if (job && job.id) map[job.id] = s.id;
                });
                savedMap.current = map;
            } catch (err) {
                console.error('Failed to fetch saved jobs', err);
            }
        };
        fetchSavedJobsOnMount();
    }, []);

    useEffect(() => {
        if (viewMode === 'saved') {
            fetchSavedJobs();
        } else if (viewMode === 'applications') {
            (async () => {
                const data = await fetchApplications();
                setApplications(data);
            })();
        }
    }, [viewMode]);


    const fetchSavedJobs = async () => {
        try {
            const res = await api.get('/api/saved-jobs/');
            const data = res.data.results || res.data || [];
            setSavedJobs(data);
            const map = {};
            data.forEach(s => {
                const job = s.job || s.job_details;
                if (job && job.id) map[job.id] = s.id;
            });
            savedMap.current = map;
            setJobs(prev => prev.map(j => ({ ...j, is_saved: !!map[j.id] })));
        } catch (err) {
            console.error('Failed to fetch saved jobs', err);
        }
    };

    const handleToggleSave = async (e, job) => {
        e.preventDefault();
        e.stopPropagation();
        try {
            if (job.is_saved) {
                const savedId = savedMap.current[job.id];
                if (!savedId) {
                    await fetchSavedJobs();
                    return;
                }
                await api.delete(`/api/saved-jobs/${savedId}/`);
                delete savedMap.current[job.id];
                setJobs(prev => prev.map(j => j.id === job.id ? { ...j, is_saved: false } : j));
                setSavedJobs(prev => prev.filter(s => (s.job || s.job_details)?.id !== job.id));
            } else {
                const res = await api.post('/api/saved-jobs/', { job: job.id });
                const saved = res.data;
                savedMap.current[job.id] = saved.id;
                setJobs(prev => prev.map(j => j.id === job.id ? { ...j, is_saved: true } : j));
                setSavedJobs(prev => [saved, ...prev]);
            }
        } catch (err) {
            console.error('Failed to toggle save', err);
        }
    };

    const fetchApplications = async () => {
        try {
            const res = await api.get('/api/applications/');
            const data = res.data.results || res.data || [];
            return data;
        } catch (err) {
            console.error('Failed to fetch applications', err);
            return [];
        }
    };

    return (
        <div className="max-w-full mx-auto px-4 sm:px-6 lg:px-10 xl:px-12 py-2 animate-fade-in">
            <div className="sticky top-20 z-20 bg-gray-50/95 backdrop-blur-md py-4 border-b border-slate-200/80 mb-6">
                <div className="flex flex-col md:flex-row md:items-center justify-between gap-4">
                    <div className="min-w-0">
                        <div className="flex flex-col sm:flex-row sm:items-center gap-3 sm:gap-4">
                            <div>
                                <h1 className="text-2xl sm:text-3xl font-bold text-gray-900">
                                    {viewMode === 'explore' ? 'Explore Jobs' : viewMode === 'saved' ? 'Saved Jobs' : 'Application Status'}
                                </h1>
                                <p className="text-xs sm:text-sm text-gray-500">Find the perfect role for your next career move</p>
                            </div>
                            <div className="grid grid-cols-3 w-full sm:w-auto sm:inline-flex rounded-xl border border-gray-200 bg-white p-1 shadow-sm" role="group" aria-label="Job views">
                                {[
                                    { key: 'explore', label: 'Explore Jobs', icon: Search, onClick: () => { setViewMode('explore'); fetchJobs(); } },
                                    { key: 'saved', label: 'Saved Jobs', icon: Bookmark, onClick: async () => { setViewMode('saved'); await fetchSavedJobs(); } },
                                    { key: 'applications', label: 'Application Status', icon: ClipboardList, onClick: () => setViewMode('applications') },
                                ].map(({ key, label, icon: Icon, onClick }) => (
                                    <button
                                        key={key}
                                        type="button"
                                        onClick={onClick}
                                        aria-pressed={viewMode === key}
                                        className={`flex items-center justify-center gap-1.5 px-2 sm:px-3 py-2 rounded-lg text-xs sm:text-sm font-semibold text-center sm:whitespace-nowrap transition-colors ${viewMode === key ? 'bg-primary-600 text-white shadow' : 'text-gray-600 hover:bg-gray-100'}`}
                                    >
                                        <Icon className="w-4 h-4 shrink-0 hidden sm:block" /> {label}
                                    </button>
                                ))}
                            </div>
                        </div>
                    </div>

                    <div className="relative group flex-1 max-w-md">
                        <Search className="absolute left-3 top-1/2 -translate-y-1/2 text-gray-400 group-focus-within:text-primary-500 transition-colors w-5 h-5" />
                        <input
                            type="text"
                            placeholder="Search jobs by title, skill, or category..."
                            className="w-full pl-10 pr-4 py-2.5 rounded-xl border border-gray-200 focus:ring-4 focus:ring-primary-500/10 focus:border-primary-500 outline-none transition-all shadow-sm bg-white"
                            value={search}
                            onChange={(e) => setSearch(e.target.value)}
                        />
                    </div>
                </div>
            </div>

            <div className="flex flex-col lg:flex-row gap-6 lg:h-[calc(100vh-210px)] lg:overflow-hidden">
                <div className="flex-1 lg:overflow-y-auto lg:pr-3 space-y-3 scroll-smooth">
                    {loading ? (
                        <div className="flex flex-col items-center justify-center py-20 text-gray-400">
                            <Loader2 className="w-10 h-10 animate-spin mb-4 text-primary-500" />
                            <p className="font-medium">Finding the best jobs for you...</p>
                        </div>
                    ) : viewMode === 'saved' ? (
                        <div className="space-y-3">
                            {savedJobs.length === 0 ? (
                                <div className="card py-12 text-center">
                                    <p className="text-slate-500">You haven&apos;t saved any jobs yet.</p>
                                </div>
                            ) : (
                                savedJobs.map(s => {
                                    const job = s.job_details || s.job;
                                    return (
                                        <Link key={s.id} to={`/jobs/${job.id}`} className="card group flex flex-col gap-3 border border-slate-200 p-4 transition duration-200 hover:border-primary-500/50 hover:shadow-sm">
                                            <div className="flex flex-col gap-3 lg:flex-row lg:items-start lg:justify-between">
                                                <div className="flex-1">
                                                    <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
                                                        <h3 className="text-base font-semibold text-slate-900 transition-colors group-hover:text-primary-600">{job.title}</h3>
                                                        <span className={`inline-flex items-center rounded-full px-2.5 py-1 text-[11px] font-semibold ${job.job_type === 'Full Time' ? 'bg-green-50 text-green-700' :
                                                                job.job_type === 'Part Time' ? 'bg-blue-50 text-blue-700' :
                                                                    'bg-gray-100 text-gray-700'
                                                            }`}>{job.job_type}</span>
                                                    </div>
                                                    <p className="text-sm text-slate-500 line-clamp-2">{jobSummary(job.description)}</p>
                                                </div>
                                                <div className="flex h-14 w-14 items-center justify-center rounded-xl bg-slate-100 sm:h-16 sm:w-16">
                                                    <Briefcase className="h-6 w-6 text-slate-500" />
                                                </div>
                                            </div>
                                            <div className="flex items-center justify-between mt-2">
                                                <div className="grid gap-2 text-sm text-slate-500 sm:grid-cols-3 w-full">
                                                    <div className="inline-flex items-center gap-2">
                                                        <MapPin className="h-4 w-4 text-slate-400" />
                                                        <span>{workModeLabel(job.location_type)}</span>
                                                    </div>
                                                    <div className="inline-flex items-center gap-2">
                                                        <IndianRupee className="h-4 w-4 text-slate-400" />
                                                        <span>{formatPay(job)}</span>
                                                    </div>
                                                    <div className="inline-flex items-center gap-2 font-medium text-primary-600 justify-start sm:justify-end">Apply <ChevronRight className="h-4 w-4" /></div>
                                                </div>
                                                <div className="ml-4">
                                                    <button onClick={(e) => handleToggleSave(e, job)} className="inline-flex items-center gap-2 rounded-xl px-3 py-1 text-sm font-medium bg-primary-600 text-white">
                                                        <Bookmark className="w-4 h-4" />
                                                        <span>Unsave</span>
                                                    </button>
                                                </div>
                                            </div>
                                        </Link>
                                    )
                                })
                            )}
                        </div>
                    ) : viewMode === 'applications' ? (
                        <div className="space-y-3">
                            {applications.length === 0 ? (
                                <div className="card py-12 text-center">
                                    <p className="text-slate-500">You have no applications yet.</p>
                                </div>
                            ) : (
                                applications.map(app => (
                                    <div key={app.id} className="card flex items-center justify-between p-4">
                                        <div>
                                            <h3 className="font-semibold text-slate-900">{app.job_title || app.job?.title}</h3>
                                            <p className="text-sm text-slate-500">Status: <span className="font-medium text-primary-600">{app.status}</span></p>
                                        </div>
                                        <div className="text-sm text-slate-500">Applied: {new Date(app.applied_at).toLocaleDateString()}</div>
                                    </div>
                                ))
                            )}
                        </div>
                    ) : (
                        <div className="space-y-3">
                            {jobs.map((job) => (
                                <Link
                                    key={job.id}
                                    to={`/jobs/${job.id}`}
                                    className="card group flex flex-col gap-3 border border-slate-200 p-4 transition duration-200 hover:border-primary-500/50 hover:shadow-sm"
                                >
                                    <div className="flex flex-col gap-3 lg:flex-row lg:items-start lg:justify-between">
                                        <div className="flex-1">
                                            <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
                                                <h3 className="text-base font-semibold text-slate-900 transition-colors group-hover:text-primary-600">
                                                    {job.title}
                                                </h3>
                                                <span className={`inline-flex items-center rounded-full px-2.5 py-1 text-[11px] font-semibold ${job.job_type === 'Full Time' ? 'bg-green-50 text-green-700' :
                                                        job.job_type === 'Part Time' ? 'bg-blue-50 text-blue-700' :
                                                            'bg-gray-100 text-gray-700'
                                                    }`}>
                                                    {job.job_type}
                                                </span>
                                            </div>
                                            <p className="text-sm text-slate-500 line-clamp-2">
                                                {jobSummary(job.description)}
                                            </p>
                                        </div>
                                        <div className="flex h-14 w-14 items-center justify-center rounded-xl bg-slate-100 sm:h-16 sm:w-16">
                                            <Briefcase className="h-6 w-6 text-slate-500" />
                                        </div>
                                    </div>

                                    <div className="flex items-center justify-between mt-2">
                                        <div className="grid gap-2 text-sm text-slate-500 sm:grid-cols-3 w-full">
                                            <div className="inline-flex items-center gap-2">
                                                <MapPin className="h-4 w-4 text-slate-400" />
                                                <span>{workModeLabel(job.location_type)}</span>
                                            </div>
                                            <div className="inline-flex items-center gap-2">
                                                <IndianRupee className="h-4 w-4 text-slate-400" />
                                                <span>{formatPay(job)}</span>
                                            </div>
                                            <div className="inline-flex items-center gap-2 font-medium text-primary-600 justify-start sm:justify-end">
                                                Apply <ChevronRight className="h-4 w-4" />
                                            </div>
                                        </div>

                                        <div className="ml-4">
                                            <button onClick={(e) => handleToggleSave(e, job)} className={`inline-flex items-center gap-2 rounded-xl px-3 py-1 text-sm font-medium ${job.is_saved ? 'bg-primary-600 text-white' : 'bg-white border border-slate-200 text-slate-700'}`}>
                                                <Bookmark className="w-4 h-4" />
                                                <span>{job.is_saved ? 'Saved' : 'Save'}</span>
                                            </button>
                                        </div>
                                    </div>
                                </Link>
                            ))}
                        </div>
                    )}
                </div>

                <aside className="w-full lg:w-80 xl:w-96 flex-shrink-0 lg:self-start">
                    <div className="filter-card rounded-2xl border border-slate-200 bg-white p-5 shadow-sm">
                        <div className="flex items-center justify-between gap-2 mb-4">
                            <div className="flex min-w-0 items-center gap-2">
                                <Filter className="h-5 w-5 flex-shrink-0 text-primary-600" />
                                <h2 className="text-lg font-semibold text-slate-900">Filters</h2>
                                {activeFilterCount > 0 && (
                                    <span className="text-[11px] font-semibold text-primary-700 bg-primary-50 px-2 py-0.5 rounded-full whitespace-nowrap">
                                        {activeFilterCount} active
                                    </span>
                                )}
                            </div>
                            <div className="flex flex-shrink-0 items-center gap-2">
                                <button
                                    type="button"
                                    className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 transition hover:bg-slate-50"
                                    onClick={() => setFilters(EMPTY_FILTERS)}
                                >
                                    Reset
                                </button>
                                <button
                                    type="button"
                                    className="rounded-lg bg-primary-600 px-3 py-1.5 text-xs font-semibold text-white transition hover:bg-primary-700"
                                    onClick={fetchJobs}
                                >
                                    Apply Filters
                                </button>
                            </div>
                        </div>
                        <div className="space-y-4">
                            <FilterGroup title="Work Mode">
                                {WORK_MODES.map((o) => (
                                    <Chip key={o.value} active={filters.location_types.includes(o.value)} onClick={() => toggleChip('location_types', o.value)}>{o.label}</Chip>
                                ))}
                            </FilterGroup>

                            <FilterGroup title="Job Type">
                                {JOB_TYPES.map((o) => (
                                    <Chip key={o.value} active={filters.job_types.includes(o.value)} onClick={() => toggleChip('job_types', o.value)}>{o.label}</Chip>
                                ))}
                            </FilterGroup>

                            <div>
                                <p className="text-sm font-semibold text-slate-800 mb-2">Category</p>
                                <select
                                    className="w-full rounded-xl border border-slate-200 bg-white px-3 py-2.5 text-sm text-slate-700 shadow-sm outline-none transition focus:border-primary-500 focus:ring-2 focus:ring-primary-500/10"
                                    value={filters.category}
                                    onChange={(e) => setFilters({ ...filters, category: e.target.value })}
                                    aria-label="Category"
                                >
                                    <option value="">All categories</option>
                                    {categories.map((c) => (
                                        <option key={c.name} value={c.name}>{c.name} ({c.count})</option>
                                    ))}
                                </select>
                            </div>

                            <div>
                                <p className="text-sm font-semibold text-slate-800 mb-3">Salary Range</p>
                                <input
                                    type="range"
                                    min={0}
                                    max={SALARY_STEPS.length - 1}
                                    step={1}
                                    value={filters.salary_step}
                                    onChange={(e) => setFilters({ ...filters, salary_step: Number(e.target.value) })}
                                    aria-label="Minimum monthly salary"
                                    aria-valuetext={SALARY_STEPS[filters.salary_step].label}
                                    className="w-full accent-primary-600 cursor-pointer"
                                />
                                <div className="flex justify-between text-[11px] text-slate-500 mt-1">
                                    {SALARY_STEPS.map((step) => <span key={step.label}>{step.label}</span>)}
                                </div>
                                <p className="text-xs text-slate-500 mt-2">
                                    {filters.salary_step
                                        ? `Minimum: ₹${SALARY_STEPS[filters.salary_step].value.toLocaleString('en-IN')} / mo`
                                        : 'Any salary'}
                                </p>
                            </div>

                        </div>
                    </div>
                </aside>
            </div>
        </div>
    );
};

export default CandidateDashboard;
