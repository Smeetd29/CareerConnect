import { useEffect, useState } from 'react';
import { useParams } from 'react-router-dom';
import api from '../axios';

const dateFormat = new Intl.DateTimeFormat(undefined, {
    dateStyle: 'full',
    timeStyle: 'long',
});

function BookingForm({ token }) {
    const endpoint = `/api/agents/schedule/${encodeURIComponent(token)}/`;
    const [proposal, setProposal] = useState(null);
    const [chosenSlot, setChosenSlot] = useState('');
    const [booking, setBooking] = useState(null);
    const [submitting, setSubmitting] = useState(false);
    const [error, setError] = useState('');

    useEffect(() => {
        const controller = new AbortController();
        api.get(endpoint, { signal: controller.signal })
            .then(({ data }) => setProposal(data))
            .catch((err) => {
                if (!controller.signal.aborted) {
                    setError(err.response?.data?.error || 'Unable to load the interview link.');
                }
            });
        return () => controller.abort();
    }, [endpoint]);

    async function confirmSlot(event) {
        event.preventDefault();
        setSubmitting(true);
        setError('');
        try {
            const { data } = await api.post(`${endpoint}confirm/`, { chosen_slot: chosenSlot });
            setBooking(data);
        } catch (err) {
            setError(err.response?.data?.error || 'Unable to confirm this interview time.');
        } finally {
            setSubmitting(false);
        }
    }

    return (
        <section className="card mx-auto mt-8 max-w-lg space-y-5">
            <h1 className="text-2xl font-bold text-gray-900">Schedule your interview</h1>
            {proposal && <p className="text-gray-600">{proposal.job_title} at {proposal.company_name}</p>}
            {error && <p role="alert" className="rounded-lg bg-red-50 p-3 text-red-700">{error}</p>}
            {!proposal && !error && <p role="status" className="text-gray-500">Loading interview times…</p>}
            {(booking || proposal?.status === 'confirmed') && (
                <div role="status" className="space-y-2 rounded-lg bg-green-50 p-4 text-green-800">
                    <p className="font-semibold">Your interview is confirmed.</p>
                    {booking && <p>{dateFormat.format(new Date(booking.scheduled_at))}</p>}
                    {booking?.meeting_link && /^https?:\/\//i.test(booking.meeting_link) && (
                        <a className="underline" href={booking.meeting_link} rel="noreferrer">Open meeting link</a>
                    )}
                </div>
            )}
            {proposal?.status === 'pending' && !booking && (
                <form onSubmit={confirmSlot} className="space-y-4">
                    <fieldset disabled={submitting} className="space-y-2">
                        <legend className="mb-2 font-medium text-gray-900">Choose a time in your local time zone</legend>
                        {proposal.proposed_slots.map((slot) => (
                            <label key={slot.datetime} className="flex cursor-pointer items-center gap-3 rounded-lg border border-gray-200 p-3">
                                <input type="radio" name="slot" value={slot.datetime} checked={chosenSlot === slot.datetime}
                                    onChange={(event) => setChosenSlot(event.target.value)} required />
                                {dateFormat.format(new Date(slot.datetime))}
                            </label>
                        ))}
                    </fieldset>
                    <button type="submit" className="btn-primary" disabled={!chosenSlot || submitting}>
                        {submitting ? 'Confirming…' : 'Confirm interview'}
                    </button>
                </form>
            )}
            {proposal && !['pending', 'confirmed'].includes(proposal.status) && (
                <p className="text-gray-600">This interview link is no longer available.</p>
            )}
        </section>
    );
}

export default function SchedulePage() {
    const { token } = useParams();
    return <div className="px-4"><BookingForm key={token} token={token} /></div>;
}
