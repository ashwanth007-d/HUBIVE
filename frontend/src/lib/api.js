import axios from 'axios'

const FALLBACK_API_URL = 'https://vid-gen-984m.onrender.com'

export const getApiUrl = () => {
  const envUrl = import.meta.env.VITE_API_URL
  if (!envUrl) return FALLBACK_API_URL

  if (typeof window !== 'undefined') {
    const host = window.location.hostname
    const isLocal = host === 'localhost' || host === '127.0.0.1'
    const isEnvLocal = envUrl.includes('localhost') || envUrl.includes('127.0.0.1') || envUrl.includes('0.0.0.0')
    if (!isLocal && isEnvLocal) return FALLBACK_API_URL
  }

  return envUrl
}

export const API_URL = getApiUrl()

export const apiClient = axios.create({
  baseURL: API_URL,
})

// YouTube OAuth / upload endpoints disabled on the frontend
// export const getYoutubeConnectStatus = (headers) =>
//   apiClient.get('/api/youtube/connect/status', { headers })

// export const postYoutubeConnect = (payload, headers) =>
//   apiClient.post('/api/youtube/connect', payload, { headers })

// export const getYoutubeMetadata = (jobId, headers) =>
//   apiClient.get(`/api/youtube/metadata/${jobId}`, { headers })

// export const generateYoutubeMetadata = (jobId, headers, force = false) =>
//   apiClient.post(`/api/youtube/metadata/${jobId}`, {}, { headers, params: { force: force ? 1 : 0 } })

// export const getYoutubeStatus = (jobId, headers) =>
//   apiClient.get(`/api/youtube/status/${jobId}`, { headers })

// export const uploadYoutubeVideo = (jobId, headers) =>
//   apiClient.post(`/api/youtube/upload/${jobId}`, {}, { headers })

export const getVideoPresignedUrl = (jobId, headers, download = false) =>
  apiClient.get(`/api/video/${jobId}`, { headers, params: download ? { download: 1 } : {} })
