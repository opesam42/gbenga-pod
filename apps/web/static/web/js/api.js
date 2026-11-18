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

    async function uploadAttempt(url, formData, config, onProgress) {
        const csrfResponse = await fetch(config.csrfUrl, {
            credentials: 'same-origin',
            cache: 'no-store',
            headers: { Accept: 'application/json' },
        });
        const csrfData = await readResponse(csrfResponse);
        if (!csrfResponse.ok || !csrfData?.csrfToken) {
            throw new ApiError(csrfResponse.status, csrfData);
        }

        return new Promise((resolve, reject) => {
            const xhr = new XMLHttpRequest();
            xhr.open('POST', url);
            xhr.withCredentials = true;
            xhr.setRequestHeader('Accept', 'application/json');
            xhr.setRequestHeader('X-CSRFToken', csrfData.csrfToken);

            xhr.upload.addEventListener('progress', (event) => {
                if (event.lengthComputable) {
                    onProgress(Math.round((event.loaded / event.total) * 100));
                }
            });

            xhr.addEventListener('load', () => {
                let data = null;
                try {
                    data = xhr.responseText ? JSON.parse(xhr.responseText) : null;
                } catch {
                    data = null;
                }

                if (xhr.status >= 200 && xhr.status < 300) {
                    resolve(data);
                } else {
                    reject(new ApiError(xhr.status, data));
                }
            });

            xhr.addEventListener('error', () => {
                reject(new Error('Network error while uploading the file.'));
            });
            xhr.addEventListener('abort', () => {
                reject(new Error('Upload was cancelled.'));
            });
            xhr.send(formData);
        });
    }

    async function upload(url, formData, config, onProgress) {
        try {
            return await uploadAttempt(url, formData, config, onProgress);
        } catch (error) {
            if (!(error instanceof ApiError) || error.status !== 401 || !config.refreshUrl) {
                throw error;
            }

            try {
                await request(
                    config.refreshUrl,
                    { method: 'POST' },
                    config,
                    false,
                );
            } catch (refreshError) {
                if (config.logoutUrl) {
                    try {
                        await request(
                            config.logoutUrl,
                            { method: 'POST' },
                            config,
                            false,
                        );
                    } catch (logoutError) {
                        console.error('Could not clear the expired auth cookies.', logoutError);
                    }
                }
                throw error;
            }

            return uploadAttempt(url, formData, config, onProgress);
        }
    }

    function uploadToStorage(url, file, contentType, onProgress) {
        return new Promise((resolve, reject) => {
            const xhr = new XMLHttpRequest();
            xhr.open('PUT', url);
            xhr.setRequestHeader('Content-Type', contentType || 'audio/mpeg');

            xhr.upload.addEventListener('progress', (event) => {
                if (event.lengthComputable && typeof onProgress === 'function') {
                    onProgress(Math.round((event.loaded / event.total) * 100));
                }
            });

            xhr.addEventListener('load', () => {
                if (xhr.status >= 200 && xhr.status < 300) {
                    resolve();
                } else {
                    reject(new Error(`Storage upload failed with status ${xhr.status}`));
                }
            });

            xhr.addEventListener('error', () => {
                reject(new Error('Network error while uploading audio to storage.'));
            });

            xhr.addEventListener('abort', () => {
                reject(new Error('Storage upload was cancelled.'));
            });

            xhr.send(file);
        });
    }

    window.podcastApi = {
        ApiError,
        request(url, options = {}, config = {}) {
            return request(url, options, config, options.auth !== false);
        },
        upload(url, formData, config = {}, onProgress = () => {}) {
            return upload(url, formData, config, onProgress);
        },
        uploadToStorage(url, file, contentType, onProgress = () => {}) {
            return uploadToStorage(url, file, contentType, onProgress);
        },
    };
})();
