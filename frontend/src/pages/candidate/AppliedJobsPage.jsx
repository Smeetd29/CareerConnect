import { useState, useEffect, useMemo } from 'react';
import api from '../../axios';
import { Briefcase, Clock, ChevronRight, Loader2, PartyPopper, Star, Eye, XCircle, Send } from 'lucide-react';
import { Link } from 'react-router-dom';

// What each status means for the candidate.
const STATUS_INFO = {
    ACCEPTED: { label: 'Accepted', note: 'Congratulations! The recruiter accepted your application.', badge: 'bg-green-100 text-green-800 border-green-200', card: 'border-green-300 bg-green-50/40', icon: PartyPopper },
    SHORTLISTED: { label: 'Shortlisted', note: 'You are on the shortlist. Expect to hear from the recruiter.', badge: 'bg-blue-100 text-blue-800 border-blue-200', card: '', icon: Star },
    REVIEWING: { label: 'Under review', note: 'The recruiter is reviewing your application.', badge: 'bg-yellow-100 text-yellow-800 border-yellow-200', card: '', icon: Eye },
    REJECTED: { label: 'Not selected', note: 'The recruiter went with other candidates this time.', badge: 'bg-red-50 text-red-700 border-red-200', card: '', icon: XCircle },
    PENDING: { label: 'Applied', note: 'Submitted. The recruiter has not reviewed it yet.', badge: 'bg-gray-100 text-gray-700 border-gray-200', card: '', icon: Send },
    DRAFT: { label: 'Draft', note: 'Not submitted yet.', badge: 'bg-gray-100 text-gray-500 border-gray-200', card: '', icon: Send },
};
const FILTERS = [
    { key: 'ALL', label: 'All' },
    { key: 'ACCEPTED', label: 'Accepted' },
    { key: 'SHORTLISTED', label: 'Shortlisted' },
    { key: 'REVIEWING', label: 'Under review' },
    { key: 'PENDING', label: 'Applied' },
    { key: 'REJECTED', label: 'Not selected' },
];

const formatDate = (value) => new Date(value).toLocaleDateString(undefined, { dateStyle: 'medium' });

const AppliedJobsPage = () => {
    const [applications, setApplications] = useState([]);
    const [loading, setLoading] = useState(true);
    const [filter, setFilter] = useState('ALL');

    useEffect(() => {
        const fetchApplications = async () => {
            try {
                const response = await api.get('/api/applications/');
                const data = response.data.results || response.data || [];
                setApplications(Array.isArray(data) ? data : []);
            } catch (error) {
                console.error('Failed to fetch applications', error);
            } finally {
                setLoading(false);
            }
        };
        fetchApplications();
    }, []);

    const counts = useMemo(() => {
        const c = { ALL: applications.length };
        applications.forEach((a) => { c[a.status] = (c[a.status] || 0) + 1; });
        return c;
    }, [applications]);

    const visible = filter === 'ALL' ? applications : applications.filter((a) => a.status === filter);

    return (
        <div className="max-w-5xl mx-auto py-12 px-4 sm:px-6 lg:px-8 space-y-8 animate-fade-in">
            <div>
                <h1 className="text-3xl font-bold text-gray-900">My Applications</h1>
                <p className="text-gray-500">Track the status of every job you applied to</p>
            </div>

            {!loading && applications.length > 0 && (
                <div className="flex flex-wrap gap-2" role="group" aria-label="Filter by status">
                    {FILTERS.filter((f) => f.key === 'ALL' || counts[f.key]).map((f) => (
                        <button
                            key={f.key}
                            type="button"
                            onClick={() => setFilter(f.key)}
                            aria-pressed={filter === f.key}
                            className={`px-3 py-1.5 rounded-full text-sm font-semibold border transition-colors ${filter === f.key ? 'bg-primary-600 text-white border-primary-600' : 'bg-white text-gray-700 border-gray-200 hover:bg-gray-50'}`}
                        >
                            {f.label} <span className="opacity-75">({counts[f.key] || 0})</span>
                        </button>
                    ))}
                </div>
            )}

            {loading ? (
                <div className="flex justify-center py-20">
                    <Loader2 className="w-10 h-10 animate-spin text-primary-500" />
                </div>
            ) : applications.length === 0 ? (
                <div className="card py-20 text-center">
                    <Briefcase className="w-16 h-16 text-gray-200 mx-auto mb-4" />
                    <h3 className="text-xl font-bold text-gray-900">No applications yet</h3>
                    <p className="text-gray-500 mb-6">You haven&apos;t applied to any jobs yet.</p>
                    <Link to="/candidate" className="btn btn-primary">Browse Jobs</Link>
                </div>
            ) : (
                <div className="space-y-4">
                    {visible.map((app) => {
                        const info = STATUS_INFO[app.status] || STATUS_INFO.PENDING;
                        const Icon = info.icon;
                        const lastChange = (app.status_history || [])[0];
                        return (
                            <div key={app.id} className={`card flex flex-col sm:flex-row sm:items-center justify-between gap-4 group hover:border-primary-500/50 transition-all ${info.card}`}>
                                <div className="flex items-start gap-5 min-w-0">
                                    <div className="p-4 bg-gray-50 rounded-xl group-hover:bg-primary-50 transition-colors shrink-0">
                                        <Briefcase className="w-6 h-6 text-gray-400 group-hover:text-primary-600" />
                                    </div>
                                    <div className="min-w-0">
                                        <h3 className="text-lg font-bold text-gray-900 group-hover:text-primary-600">
                                            {app.job_title || app.job_details?.title || 'Job'}
                                        </h3>
                                        <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-sm text-gray-500 mt-1">
                                            {(app.company_name || app.job_details?.company) && (
                                                <span className="font-semibold text-slate-700">{app.company_name || app.job_details?.company}</span>
                                            )}
                                            <span className="flex items-center gap-1.5"><Clock className="w-4 h-4" /> Applied {formatDate(app.applied_at)}</span>
                                            {lastChange && <span>Updated {formatDate(lastChange.changed_at)}</span>}
                                        </div>
                                        <p className="text-sm text-gray-600 mt-2">{info.note}</p>
                                    </div>
                                </div>

                                <div className="flex items-center gap-4 shrink-0">
                                    <span className={`flex items-center gap-1.5 px-3 py-1 rounded-full text-xs font-bold border ${info.badge}`}>
                                        <Icon className="w-3.5 h-3.5" /> {info.label}
                                    </span>
                                    <Link to={`/jobs/${app.job}`} aria-label="Open job" className="p-2 text-gray-400 hover:text-primary-600 hover:bg-primary-50 rounded-lg transition-all">
                                        <ChevronRight className="w-6 h-6" />
                                    </Link>
                                </div>
                            </div>
                        );
                    })}
                </div>
            )}
        </div>
    );
};

export default AppliedJobsPage;
