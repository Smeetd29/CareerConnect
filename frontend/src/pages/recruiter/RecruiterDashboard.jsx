import { useState, useEffect, useMemo } from 'react';
import api from '../../axios';
import { Plus, Users, Briefcase, ChevronRight, Loader2, Trash2, Search, X } from 'lucide-react';
import { Link } from 'react-router-dom';

const RecruiterDashboard = () => {
    const [jobs, setJobs] = useState([]);
    const [loading, setLoading] = useState(true);
    const [query, setQuery] = useState('');
    const [onlyWithApplicants, setOnlyWithApplicants] = useState(false);

    const fetchMyJobs = async () => {
        try {
            const response = await api.get('/api/jobs/?manage=true');
            setJobs(response.data);
        } catch (error) {
            console.error('Failed to fetch jobs');
        } finally {
            setLoading(false);
        }
    };

    useEffect(() => {
        fetchMyJobs();
    }, []);

    const handleDelete = async (id) => {
        if (window.confirm('Are you sure you want to delete this job?')) {
            try {
                await api.delete(`/api/jobs/${id}/`, {
                    withCredentials: true
                });
                setJobs(jobs.filter(job => job.id !== id));
            } catch (err) {
                alert('Failed to delete job.');
            }
        }
    };

    // Search title, category, type, location and skills of the recruiter's own jobs.
    const filteredJobs = useMemo(() => {
        const terms = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
        const titleHit = (job) => terms.length > 0 && terms.every((t) => (job.title || '').toLowerCase().includes(t));
        const matches = jobs.filter((job) => {
            if (onlyWithApplicants && !(job.applications_count > 0)) return false;
            if (!terms.length) return true;
            const haystack = [
                job.title, job.category, job.job_type, job.location_type, job.location,
                job.required_skills, job.description,
            ].flat().filter(Boolean).join(' ').toLowerCase();
            return terms.every((t) => haystack.includes(t));
        });
        // Jobs whose title matches come first; otherwise keep the newest-first order.
        return terms.length ? [...matches.filter(titleHit), ...matches.filter((j) => !titleHit(j))] : matches;
    }, [jobs, query, onlyWithApplicants]);

    return (
        <div className="max-w-7xl mx-auto py-12 px-4 sm:px-6 lg:px-8 space-y-8 animate-fade-in">
            <div className="flex justify-between items-end">
                <div>
                    <h1 className="text-3xl font-bold text-gray-900">Recruiter Dashboard</h1>
                    <p className="text-gray-500">Manage your job postings and applicants</p>
                </div>
                <Link to="/recruiter/create-job" className="btn btn-primary flex items-center gap-2">
                    <Plus className="w-5 h-5" />
                    Post New Job
                </Link>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-3 gap-6">
                <div className="card flex items-center gap-4 bg-primary-50 border-primary-100">
                    <div className="p-3 bg-primary-600 rounded-xl text-white">
                        <Briefcase className="w-6 h-6" />
                    </div>
                    <div>
                        <p className="text-sm text-primary-600 font-medium">Total Postings</p>
                        <p className="text-2xl font-bold text-primary-900">{jobs.length}</p>
                    </div>
                </div>
                <div className="card flex items-center gap-4 bg-green-50 border-green-100">
                    <div className="p-3 bg-green-600 rounded-xl text-white">
                        <Users className="w-6 h-6" />
                    </div>
                    <div>
                        <p className="text-sm text-green-600 font-medium">Total Applicants</p>
                        <p className="text-2xl font-bold text-green-900">
                            {jobs.reduce((acc, job) => acc + (job.applications_count || 0), 0)}
                        </p>
                    </div>
                </div>
            </div>

            <div className="space-y-4">
                <div className="flex flex-col md:flex-row md:items-center justify-between gap-3">
                    <h2 className="text-xl font-bold text-gray-900">
                        Your Active Jobs
                        {!loading && jobs.length > 0 && (
                            <span className="ml-2 text-sm font-medium text-gray-500">
                                {filteredJobs.length === jobs.length ? jobs.length : `${filteredJobs.length} of ${jobs.length}`}
                            </span>
                        )}
                    </h2>
                    {jobs.length > 0 && (
                        <div className="flex flex-col sm:flex-row sm:items-center gap-3">
                            <label className="flex items-center gap-2 text-sm text-gray-600 cursor-pointer select-none">
                                <input
                                    type="checkbox"
                                    checked={onlyWithApplicants}
                                    onChange={(e) => setOnlyWithApplicants(e.target.checked)}
                                    className="rounded border-gray-300 text-primary-600 focus:ring-primary-500"
                                />
                                Only jobs with applicants
                            </label>
                            <div className="relative w-full sm:w-80">
                                <Search className="w-4 h-4 text-gray-400 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
                                <input
                                    type="text"
                                    value={query}
                                    onChange={(e) => setQuery(e.target.value)}
                                    placeholder="Search by title, skill, category..."
                                    aria-label="Search your jobs"
                                    className="w-full pl-9 pr-9 py-2 border border-gray-300 rounded-lg text-sm focus:ring-2 focus:ring-primary-500 focus:border-primary-500"
                                />
                                {query && (
                                    <button
                                        type="button"
                                        onClick={() => setQuery('')}
                                        aria-label="Clear search"
                                        className="absolute right-2 top-1/2 -translate-y-1/2 p-1 text-gray-400 hover:text-gray-600"
                                    >
                                        <X className="w-4 h-4" />
                                    </button>
                                )}
                            </div>
                        </div>
                    )}
                </div>
                {loading ? (
                    <div className="flex justify-center py-20">
                        <Loader2 className="w-10 h-10 animate-spin text-primary-500" />
                    </div>
                ) : jobs.length === 0 ? (
                    <div className="card py-20 text-center">
                        <Briefcase className="w-16 h-16 text-gray-200 mx-auto mb-4" />
                        <h3 className="text-xl font-bold text-gray-900">No jobs posted yet</h3>
                        <p className="text-gray-500 mb-6">Start by creating your first job listing.</p>
                        <Link to="/recruiter/create-job" className="btn btn-primary">Create Job</Link>
                    </div>
                ) : filteredJobs.length === 0 ? (
                    <div className="card py-16 text-center">
                        <Search className="w-12 h-12 text-gray-200 mx-auto mb-3" />
                        <h3 className="text-lg font-bold text-gray-900">No jobs match your search</h3>
                        <p className="text-gray-500 mb-4">Try a different word, or clear the filters.</p>
                        <button
                            type="button"
                            onClick={() => { setQuery(''); setOnlyWithApplicants(false); }}
                            className="btn btn-secondary"
                        >
                            Clear filters
                        </button>
                    </div>
                ) : (
                    <div className="overflow-hidden card !p-0">
                        <table className="w-full text-left">
                            <thead className="bg-gray-50 border-b border-gray-100">
                                <tr>
                                    <th className="px-6 py-4 text-xs font-bold text-gray-400 uppercase tracking-wider">Job Title</th>
                                    <th className="px-6 py-4 text-xs font-bold text-gray-400 uppercase tracking-wider">Type</th>
                                    <th className="px-6 py-4 text-xs font-bold text-gray-400 uppercase tracking-wider">Applicants</th>
                                    <th className="px-6 py-4 text-xs font-bold text-gray-400 uppercase tracking-wider text-right">Actions</th>
                                </tr>
                            </thead>
                            <tbody className="divide-y divide-gray-100">
                                {filteredJobs.map((job) => (
                                    <tr key={job.id} className="hover:bg-gray-50 transition-colors group">
                                        <td className="px-6 py-4">
                                            <div className="font-bold text-gray-900">{job.title}</div>
                                            <div className="text-xs text-gray-500 mt-1">Posted on {new Date(job.created_at).toLocaleDateString()}</div>
                                        </td>
                                        <td className="px-6 py-4">
                                            <span className="px-2.5 py-1 rounded-full bg-gray-100 text-gray-700 text-xs font-bold">
                                                {job.job_type.replace('_', ' ')}
                                            </span>
                                        </td>
                                        <td className="px-6 py-4">
                                            <Link
                                                to={`/recruiter/jobs/${job.id}/applicants`}
                                                className="flex items-center gap-2 text-primary-600 font-bold hover:underline"
                                            >
                                                {job.applications_count || 0} {job.applications_count === 1 ? 'Applicant' : 'Applicants'}
                                                <ChevronRight className="w-4 h-4" />
                                            </Link>
                                        </td>
                                        <td className="px-6 py-4 text-right">
                                            <div className="flex justify-end gap-2 opacity-0 group-hover:opacity-100 transition-opacity">
                                                <button
                                                    onClick={() => handleDelete(job.id)}
                                                    className="p-2 text-red-600 hover:bg-red-50 rounded-lg transition-colors"
                                                >
                                                    <Trash2 className="w-4 h-4" />
                                                </button>
                                            </div>
                                        </td>
                                    </tr>
                                ))}
                            </tbody>
                        </table>
                    </div>
                )}
            </div>
        </div>
    );
};

export default RecruiterDashboard;
