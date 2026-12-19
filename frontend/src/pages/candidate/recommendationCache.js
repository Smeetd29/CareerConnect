import api from '../../axios';

const CACHE_TTL_MS = 30_000;
const responses = new Map();
let currentScope;
let cacheVersion = 0;

export function clearRecommendationCache() {
    cacheVersion += 1;
    responses.clear();
}

export async function loadRecommendations(scope, minMatch, refresh, signal) {
    if (scope !== currentScope || refresh) {
        clearRecommendationCache();
        currentScope = scope;
    }
    const cached = responses.get(minMatch);
    if (cached && Date.now() < cached.expiresAt) return cached.data;

    const version = cacheVersion;
    const params = { min_match: minMatch };
    if (refresh) params.refresh = true;
    const { data } = await api.get('/api/ai/recommendations/', { params, signal });
    if (version === cacheVersion && !signal?.aborted) {
        responses.set(minMatch, { data, expiresAt: Date.now() + CACHE_TTL_MS });
    }
    return data;
}
