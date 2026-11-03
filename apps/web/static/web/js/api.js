(() => {
    class ApiError extends Error {
        constructor(status, data) {
            super(data?.detail || 'The request could not be completed.');
            this.name = 'ApiError';
            this.status = status;
            this.data = data;
        }
    }

    const unsafeMethods = new Set(['POST', 'PUT', 'PATCH', 'DELETE']);

    async function readResponse(response) {
        const contentType = response.headers.get('content-type') || '';
        if (contentType.includes('application/json')) {
            return response.json();
        }
        return null;
    }

    async function send(url, options, config) {
        const method = (options.method || 'GET').toUpperCase();
        const headers = new Headers(options.headers || {});
        headers.set('Accept', 'application/json');

        let body = options.body;
        if (body && typeof body === 'object' && !(body instanceof FormData)) {
            headers.set('Content-Type', 'application/json');
            body = JSON.stringify(body);
        }

        if (unsafeMethods.has(method)) {
            const csrfResponse = await fetch(config.csrfUrl, {
                credentials: 'same-origin',
                cache: 'no-store',
                headers: { Accept: 'application/json' },
            });
            const csrfData = await readResponse(csrfResponse);
            if (!csrfResponse.ok || !csrfData?.csrfToken) {
                throw new ApiError(csrfResponse.status, csrfData);
            }
            headers.set('X-CSRFToken', csrfData.csrfToken);
        }

        return fetch(url, {
            ...options,
            method,
            headers,
            body,
            credentials: 'same-origin',
            cache: 'no-store',
        });
    }

    async function request(url, options, config, allowRefresh = true) {
        const response = await send(url, options, config);
        if (response.status === 401 && allowRefresh && config.refreshUrl) {
            const refreshResponse = await send(
                config.refreshUrl,
                { method: 'POST' },
                config,
            );

            if (refreshResponse.ok) {
                const retryResponse = await send(url, options, config);
                const retryData = await readResponse(retryResponse);
                if (!retryResponse.ok) {
                    throw new ApiError(retryResponse.status, retryData);
                }
                return retryData;
            }

            if (config.logoutUrl) {
                try {
                    await send(config.logoutUrl, { method: 'POST' }, config);
                } catch (error) {
                    console.error('Could not clear the expired auth cookies.', error);
                }
            }
        }

        const data = await readResponse(response);
        if (!response.ok) {
            throw new ApiError(response.status, data);
        }
        return data;
    }

    window.podcastApi = {
        ApiError,
        request(url, options = {}, config = {}) {
            return request(url, options, config, options.auth !== false);
        },
    };
})();
