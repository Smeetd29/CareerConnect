import { useState, useEffect } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import api from '../../axios';
import { Briefcase, MapPin, IndianRupee, Calendar, Clock, Send, CheckCircle, AlertCircle, Loader2, ArrowLeft } from 'lucide-react';
import { useAuth } from '../../context/useAuth';
import ApplicationModal from '../../components/candidate/ApplicationModal';
import { parseJobDescription } from '../../utils/jobSections';

// "8+ years of relevant experience." -> "8+ years"; no requirement -> "Fresher OK".
const experienceShort = (text) => {
    if (!text) return 'Not specified';
    const m = text.match(/(\d+\+?\s*(?:-\s*\d+\s*)?years?)/i);
    if (m) return m[1];
    if (/no prior/i.test(text)) return 'Fresher OK';
    return 'See below';
};

const JobDetailsPage = () => {
    const { id } = useParams();
    const navigate = useNavigate();
    const { user } = useAuth();
    const [job, setJob] = useState(null);
    const [loading, setLoading] = useState(true);
    const [applied, setApplied] = useState(false);
    const [error, setError] = useState('');
    const [showForm, setShowForm] = useState(false);

    useEffect(() => {
        const controller = new AbortController();
        const fetchJob = async () => {
            try {
                const options = { signal: controller.signal };
                const [response, appsResponse] = await Promise.all([
                    api.get(`/api/jobs/${id}/`, options),
                    api.get('/api/applications/', options),
                ]);
                if (controller.signal.aborted) return;
                setJob(response.data);
                setApplied(appsResponse.data.some(app => Number(app.job) === Number(id)));
            } catch (err) {
                if (controller.signal.aborted) return;
                console.error('Failed to fetch job');
                navigate('/candidate');
            } finally {
                if (!controller.signal.aborted) setLoading(false);
            }
        };
        fetchJob();
        return () => controller.abort();
    }, [id, navigate]);

    if (loading) return (
        <div className="min-h-screen flex items-center justify-center">
            <Loader2 className="w-12 h-12 animate-spin text-primary-500" />
        </div>
    );

    if (!job) return null;

    const sections = parseJobDescription(job.description);

    return (
        <>
            <ApplicationModal
                isOpen={showForm}
                onClose={() => setShowForm(false)}
                job={job}
                user={user}
                onApplySuccess={() => setApplied(true)}
            />

            <div className="max-w-4xl mx-auto py-12 px-4 sm:px-6 lg:px-8 space-y-8 animate-fade-in">
                <button
                    onClick={() => navigate(-1)}
                    className="flex items-center gap-2 text-gray-500 hover:text-primary-600 transition-colors"
                >
                    <ArrowLeft className="w-4 h-4" />
                    Back to jobs
                </button>

                <div className="card !p-0 overflow-hidden">
                    <div className="bg-primary-600 p-8 text-white">
                        <div className="flex justify-between items-start gap-4">
                            <div>
                                <h1 className="text-3xl font-bold mb-2">{job.title}</h1>
                                <div className="flex flex-wrap gap-4 text-primary-100 italic">
                                    <span className="flex items-center gap-1.5"><Briefcase className="w-4 h-4" /> {job.category}</span>
                                    <span className="flex items-center gap-1.5"><MapPin className="w-4 h-4" /> {({ Remote: 'Remote', Hybrid: 'Hybrid', Onsite: 'On-site' })[job.location_type] || job.location_type || 'On-site'}</span>
                                </div>
                            </div>
                            <span className="bg-white/20 backdrop-blur-md px-4 py-1.5 rounded-full text-sm font-bold border border-white/30">
                                {job.job_type?.replace('_', ' ')}
                            </span>
                        </div>
                    </div>

                    <div className="p-8 space-y-8">
                        <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
                            <div className="p-4 bg-gray-50 rounded-xl">
                                <p className="text-xs font-semibold text-gray-400 uppercase mb-1">Salary</p>
                                <p className="font-bold flex items-center gap-1"><IndianRupee className="w-4 h-4 text-green-600" /> {Number(job.pay_amount) ? `${Number(job.pay_amount).toLocaleString('en-IN', { maximumFractionDigits: 0 })} ${({ Monthly: '/ mo', Weekly: '/ week', Hourly: '/ hr', 'One-time': 'one-time' })[job.pay_mode] || ''}` : 'Not disclosed'}</p>
                            </div>
                            <div className="p-4 bg-gray-50 rounded-xl">
                                <p className="text-xs font-semibold text-gray-400 uppercase mb-1">Pay Mode</p>
                                <p className="font-bold flex items-center gap-1"><Clock className="w-4 h-4 text-primary-600" /> {job.pay_mode}</p>
                            </div>
                            <div className="p-4 bg-gray-50 rounded-xl">
                                <p className="text-xs font-semibold text-gray-400 uppercase mb-1">Posted On</p>
                                <p className="font-bold flex items-center gap-1"><Calendar className="w-4 h-4 text-orange-600" /> {new Date(job.created_at).toLocaleDateString()}</p>
                            </div>
                            <div className="p-4 bg-gray-50 rounded-xl">
                                <p className="text-xs font-semibold text-gray-400 uppercase mb-1">Experience</p>
                                <p className="font-bold">{experienceShort(sections.experience)}</p>
                            </div>
                        </div>

                        <div className="space-y-8 text-gray-700">
                            <section>
                                <h2 className="text-xl font-bold text-gray-900 border-b pb-2 mb-3">Role Overview</h2>
                                <p className="leading-relaxed whitespace-pre-wrap">{sections.overview || 'No overview provided.'}</p>
                            </section>

                            {sections.responsibilities.length > 0 && (
                                <section>
                                    <h2 className="text-xl font-bold text-gray-900 border-b pb-2 mb-3">Key Responsibilities</h2>
                                    <ul className="list-disc pl-5 space-y-1.5">
                                        {sections.responsibilities.map((item) => <li key={item}>{item}</li>)}
                                    </ul>
                                </section>
                            )}

                            {(sections.required.length > 0 || sections.niceToHave.length > 0 || sections.experience || sections.education) && (
                                <section className="space-y-4">
                                    <h2 className="text-xl font-bold text-gray-900 border-b pb-2">Required Skills</h2>
                                    {sections.required.length > 0 && (
                                        <div className="flex flex-wrap gap-2">
                                            {sections.required.map((skill) => (
                                                <span key={skill} className="px-3 py-1 rounded-full bg-primary-50 text-primary-700 border border-primary-200 text-sm font-medium">{skill}</span>
                                            ))}
                                        </div>
                                    )}
                                    {sections.niceToHave.length > 0 && (
                                        <div>
                                            <p className="text-sm font-semibold text-gray-500 mb-2">Nice to have</p>
                                            <div className="flex flex-wrap gap-2">
                                                {sections.niceToHave.map((skill) => (
                                                    <span key={skill} className="px-3 py-1 rounded-full bg-gray-50 text-gray-700 border border-gray-200 text-sm">{skill}</span>
                                                ))}
                                            </div>
                                        </div>
                                    )}
                                    {(sections.experience || sections.education) && (
                                        <ul className="text-sm space-y-1">
                                            {sections.experience && <li><span className="font-semibold">Experience:</span> {sections.experience}</li>}
                                            {sections.education && <li><span className="font-semibold">Education:</span> {sections.education}</li>}
                                        </ul>
                                    )}
                                </section>
                            )}
                        </div>

                        <div className="pt-6 border-t">
                            {error && (
                                <div className="mb-4 bg-red-50 text-red-700 p-4 rounded-lg flex items-center gap-2">
                                    <AlertCircle className="w-5 h-5" /> {error}
                                </div>
                            )}

                            {applied ? (
                                <div className="bg-green-50 text-green-700 p-6 rounded-xl flex items-center justify-center gap-3 font-bold border border-green-100">
                                    <CheckCircle className="w-6 h-6" />
                                    You have already applied to this position
                                </div>
                            ) : (
                                <>
                                    {!showForm && (
                                        <button
                                            onClick={() => { setShowForm(true); setError(''); }}
                                            disabled={user?.is_recruiter}
                                            className="btn btn-primary w-full max-w-xs py-4 text-lg shadow-xl hover:shadow-primary-600/30 flex items-center justify-center gap-3 mx-auto"
                                        >
                                            <Send className="w-6 h-6" />
                                            Apply Now
                                        </button>
                                    )}
                                </>
                            )}

                            {user?.is_recruiter && (
                                <p className="text-center text-sm text-gray-400 mt-4 italic">
                                    Recruiters cannot apply to jobs.
                                </p>
                            )}
                        </div>
                    </div>
                </div>
            </div>
        </>
    );
};

export default JobDetailsPage;
