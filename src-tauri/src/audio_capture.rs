//! Native cross-platform microphone + system/tab loopback capture for Satz.
//!
//! Hard invariants:
//! - Strictly user-triggered via Tauri IPC commands (never invocable by web pages or LLMs).
//! - Streams raw 16 kHz mono little-endian int16 PCM directly to localhost sidecar RAM
//!   (`POST /audio/session/chunk`); zero audio files are written to disk.
//! - Windows: tries WASAPI Process Loopback (`ActivateAudioInterfaceAsync` scoped to this
//!   process tree so WebView2 tabs are captured without unrelated apps) and falls back cleanly
//!   to `cpal` WASAPI default render loopback, then mic-only if no render device exists.
//! - macOS: uses `cpal` CoreAudio microphone capture + probes CoreAudio Process Tap /
//!   ScreenCaptureKit dynamically, gracefully degrading to mic-only if unavailable/unpermitted.

use cpal::traits::{DeviceTrait, HostTrait, StreamTrait};
use serde::Serialize;
use std::io::{Read, Write};
use std::net::{SocketAddr, TcpStream};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};
use tauri::{AppHandle, Emitter};

pub const TARGET_SAMPLE_RATE: u32 = 16_000;
const CHUNK_TARGET_DURATION_MS: u128 = 500;
const LEVEL_EVENT_MIN_INTERVAL_MS: u128 = 120;

#[derive(Debug, Clone, Serialize)]
pub struct AudioCapabilities {
    pub mic_available: bool,
    pub mic_device_name: String,
    pub system_audio_supported: bool,
    pub system_audio_mode: String,
    pub system_audio_note: String,
}

#[derive(Debug, Clone, Serialize)]
pub struct AudioCaptureStartResult {
    pub ok: bool,
    pub session_id: String,
    pub mode: String,
    pub mic_active: bool,
    pub system_active: bool,
    pub system_audio_mode: String,
    pub fallback_notice: String,
}

#[derive(Debug, Clone, Serialize)]
pub struct AudioCaptureStatus {
    pub capturing: bool,
    pub paused: bool,
    pub session_id: String,
    pub mode: String,
    pub mic_active: bool,
    pub system_active: bool,
    pub system_audio_mode: String,
}

struct ActiveCaptureSession {
    session_id: String,
    mode: String,
    mic_active: bool,
    system_active: bool,
    system_audio_mode: String,
    stop_flag: Arc<AtomicBool>,
    paused_flag: Arc<AtomicBool>,
    workers: Vec<JoinHandle<()>>,
}

#[derive(Default)]
pub struct AudioCaptureState {
    active: Mutex<Option<ActiveCaptureSession>>,
}

impl AudioCaptureState {
    pub fn check_capabilities(&self) -> AudioCapabilities {
        let host = cpal::default_host();
        let mic_dev = host.default_input_device();
        let mic_available = mic_dev.is_some();
        let mic_device_name = mic_dev
            .and_then(|d| d.name().ok())
            .unwrap_or_else(|| "None".to_string());

        let (sys_ok, sys_mode, sys_note) = detect_system_audio_capability(&host);

        AudioCapabilities {
            mic_available,
            mic_device_name,
            system_audio_supported: sys_ok,
            system_audio_mode: sys_mode,
            system_audio_note: sys_note,
        }
    }

    pub fn get_status(&self) -> AudioCaptureStatus {
        let guard = self.active.lock().unwrap();
        if let Some(ref sess) = *guard {
            AudioCaptureStatus {
                capturing: !sess.stop_flag.load(Ordering::SeqCst),
                paused: sess.paused_flag.load(Ordering::SeqCst),
                session_id: sess.session_id.clone(),
                mode: sess.mode.clone(),
                mic_active: sess.mic_active,
                system_active: sess.system_active,
                system_audio_mode: sess.system_audio_mode.clone(),
            }
        } else {
            AudioCaptureStatus {
                capturing: false,
                paused: false,
                session_id: String::new(),
                mode: String::new(),
                mic_active: false,
                system_active: false,
                system_audio_mode: String::new(),
            }
        }
    }

    pub fn start_capture(
        &self,
        app: AppHandle,
        base_url: String,
        token: String,
        session_id: String,
        mode: String,
    ) -> Result<AudioCaptureStartResult, String> {
        let _ = self.stop_capture();

        let norm_mode = match mode.trim().to_lowercase().as_str() {
            "meeting" => "meeting",
            "voice_prompt" => "voice_prompt",
            "command_prompt" => "command_prompt",
            _ => "thought",
        }
        .to_string();

        let want_system = norm_mode == "meeting";
        let stop_flag = Arc::new(AtomicBool::new(false));
        let paused_flag = Arc::new(AtomicBool::new(false));
        let mut workers: Vec<JoinHandle<()>> = Vec::new();

        // 1. Microphone stream (cross-platform via cpal)
        let mic_active = match spawn_cpal_input_worker(
            app.clone(),
            base_url.clone(),
            token.clone(),
            session_id.clone(),
            "mic".to_string(),
            false,
            stop_flag.clone(),
            paused_flag.clone(),
        ) {
            Ok(jh) => {
                workers.push(jh);
                true
            }
            Err(mic_err) => {
                if !want_system {
                    return Err(format!("Microphone capture unavailable: {mic_err}"));
                }
                false
            }
        };

        // 2. Optional tab / system loopback for meeting mode
        let mut system_active = false;
        let mut system_audio_mode = "disabled".to_string();
        let mut fallback_notice = String::new();

        if want_system {
            let (jh_opt, sys_mode, note) = spawn_system_loopback_worker(
                app,
                base_url,
                token,
                session_id.clone(),
                stop_flag.clone(),
                paused_flag.clone(),
            );
            system_audio_mode = sys_mode;
            if let Some(jh) = jh_opt {
                workers.push(jh);
                system_active = true;
            } else {
                fallback_notice = note;
            }
        }

        if !mic_active && !system_active {
            stop_flag.store(true, Ordering::SeqCst);
            for jh in workers {
                let _ = jh.join();
            }
            return Err(
                "Neither microphone nor system audio capture could be initialized on this device."
                    .to_string(),
            );
        }

        let res = AudioCaptureStartResult {
            ok: true,
            session_id: session_id.clone(),
            mode: norm_mode.clone(),
            mic_active,
            system_active,
            system_audio_mode: system_audio_mode.clone(),
            fallback_notice,
        };

        let mut guard = self.active.lock().unwrap();
        *guard = Some(ActiveCaptureSession {
            session_id,
            mode: norm_mode,
            mic_active,
            system_active,
            system_audio_mode,
            stop_flag,
            paused_flag,
            workers,
        });
        Ok(res)
    }

    pub fn pause_capture(&self) -> Result<(), String> {
        let guard = self.active.lock().unwrap();
        let Some(ref sess) = *guard else {
            return Err("No active audio capture session.".to_string());
        };
        sess.paused_flag.store(true, Ordering::SeqCst);
        Ok(())
    }

    pub fn resume_capture(&self) -> Result<(), String> {
        let guard = self.active.lock().unwrap();
        let Some(ref sess) = *guard else {
            return Err("No active audio capture session.".to_string());
        };
        sess.paused_flag.store(false, Ordering::SeqCst);
        Ok(())
    }

    pub fn stop_capture(&self) -> Result<(), String> {
        let sess_opt = {
            let mut guard = self.active.lock().unwrap();
            guard.take()
        };
        if let Some(sess) = sess_opt {
            sess.stop_flag.store(true, Ordering::SeqCst);
            for jh in sess.workers {
                let _ = jh.join();
            }
        }
        Ok(())
    }
}

/// Converts multi-channel interleaved `f32` audio into mono `f32`.
pub fn downmix_to_mono_f32(samples: &[f32], channels: usize) -> Vec<f32> {
    if samples.is_empty() {
        return Vec::new();
    }
    let ch = channels.max(1);
    if ch == 1 {
        return samples.to_vec();
    }
    let frame_count = samples.len() / ch;
    let mut out = Vec::with_capacity(frame_count);
    let inv = 1.0 / (ch as f32);
    for frame in samples.chunks_exact(ch) {
        let sum: f32 = frame.iter().copied().sum();
        out.push(sum * inv);
    }
    out
}

pub fn compute_rms_f32(mono: &[f32]) -> f32 {
    if mono.is_empty() {
        return 0.0;
    }
    let sum_sq: f32 = mono.iter().map(|&s| s * s).sum();
    (sum_sq / (mono.len() as f32)).sqrt()
}

/// Zero-dependency linear resampler normalizing any rate to 16 kHz mono little-endian `i16`.
pub fn resample_mono_to_16k_i16(mono: &[f32], src_rate: u32) -> Vec<i16> {
    if mono.is_empty() || src_rate == 0 {
        return Vec::new();
    }
    if src_rate == TARGET_SAMPLE_RATE {
        return mono
            .iter()
            .map(|&s| (s.clamp(-1.0, 1.0) * 32767.0).round() as i16)
            .collect();
    }
    let ratio = (TARGET_SAMPLE_RATE as f64) / (src_rate as f64);
    let out_len = ((mono.len() as f64) * ratio).round().max(1.0) as usize;
    let mut out = Vec::with_capacity(out_len);
    let step = ((mono.len().saturating_sub(1)) as f64) / ((out_len.saturating_sub(1)).max(1) as f64);
    for i in 0..out_len {
        let pos = (i as f64) * step;
        let idx = (pos.floor() as usize).min(mono.len() - 1);
        let next_idx = (idx + 1).min(mono.len() - 1);
        let frac = (pos - (idx as f64)) as f32;
        let val = mono[idx] + (mono[next_idx] - mono[idx]) * frac;
        out.push((val.clamp(-1.0, 1.0) * 32767.0).round() as i16);
    }
    out
}

pub fn i16_to_le_bytes(samples: &[i16]) -> Vec<u8> {
    let mut bytes = Vec::with_capacity(samples.len() * 2);
    for &s in samples {
        bytes.extend_from_slice(&s.to_le_bytes());
    }
    bytes
}

fn parse_loopback_host_port(base_url: &str) -> Result<(String, SocketAddr), String> {
    let trimmed = base_url
        .trim()
        .trim_start_matches("http://")
        .trim_start_matches("https://")
        .trim_end_matches('/');
    let host_port = trimmed.split('/').next().unwrap_or("127.0.0.1:8020").to_string();
    let addr: SocketAddr = host_port
        .parse()
        .or_else(|_| format!("127.0.0.1:{}", host_port.rsplit(':').next().unwrap_or("8020")).parse())
        .map_err(|e| format!("Invalid sidecar socket address '{host_port}': {e}"))?;
    Ok((host_port, addr))
}

fn post_pcm_chunk_to_sidecar(
    base_url: &str,
    token: &str,
    session_id: &str,
    channel: &str,
    pcm_bytes: &[u8],
) -> Result<(), String> {
    if pcm_bytes.is_empty() {
        return Ok(());
    }
    let (host_hdr, addr) = parse_loopback_host_port(base_url)?;
    let mut stream = TcpStream::connect_timeout(&addr, Duration::from_millis(900))
        .map_err(|e| format!("Sidecar audio POST connect failed: {e}"))?;
    let _ = stream.set_write_timeout(Some(Duration::from_millis(1800)));
    let _ = stream.set_read_timeout(Some(Duration::from_millis(1800)));

    let path = format!(
        "/audio/session/chunk?session_id={}&channel={}&sample_rate={}",
        session_id, channel, TARGET_SAMPLE_RATE
    );
    let hdr = format!(
        "POST {path} HTTP/1.1\r\nHost: {host_hdr}\r\nX-Satz-Token: {token}\r\nContent-Type: application/octet-stream\r\nContent-Length: {}\r\nConnection: close\r\n\r\n",
        pcm_bytes.len()
    );
    stream
        .write_all(hdr.as_bytes())
        .map_err(|e| format!("Sidecar audio header write failed: {e}"))?;
    stream
        .write_all(pcm_bytes)
        .map_err(|e| format!("Sidecar audio payload write failed: {e}"))?;
    let mut sink = [0u8; 512];
    let _ = stream.read(&mut sink);
    Ok(())
}

fn run_chunk_flush_loop<F>(
    app: &AppHandle,
    base_url: &str,
    token: &str,
    session_id: &str,
    channel: &str,
    src_rate: u32,
    shared_buf: &Arc<Mutex<Vec<f32>>>,
    stop_flag: &Arc<AtomicBool>,
    paused_flag: &Arc<AtomicBool>,
    mut on_tick: F,
) where
    F: FnMut(),
{
    let mut last_flush = Instant::now();
    let mut last_level = Instant::now();
    let min_chunk_samples = ((src_rate as usize) / 2).max(1600);

    loop {
        on_tick();
        if stop_flag.load(Ordering::SeqCst) {
            break;
        }
        thread::sleep(Duration::from_millis(60));
        if stop_flag.load(Ordering::SeqCst) {
            break;
        }

        if paused_flag.load(Ordering::SeqCst) {
            if let Ok(mut g) = shared_buf.lock() {
                g.clear();
            }
            if last_level.elapsed().as_millis() >= LEVEL_EVENT_MIN_INTERVAL_MS {
                last_level = Instant::now();
                let _ = app.emit(
                    "satz://audio-level",
                    serde_json::json!({
                        "session_id": session_id,
                        "channel": channel,
                        "rms": 0.0,
                        "paused": true,
                    }),
                );
            }
            continue;
        }

        let current_len = shared_buf.lock().map(|g| g.len()).unwrap_or(0);
        let due_by_time = last_flush.elapsed().as_millis() >= CHUNK_TARGET_DURATION_MS && current_len > 0;
        let due_by_size = current_len >= min_chunk_samples;
        if due_by_size || due_by_time {
            let drained = shared_buf
                .lock()
                .map(|mut g| std::mem::take(&mut *g))
                .unwrap_or_default();
            last_flush = Instant::now();
            if !drained.is_empty() {
                let rms = compute_rms_f32(&drained);
                if last_level.elapsed().as_millis() >= LEVEL_EVENT_MIN_INTERVAL_MS {
                    last_level = Instant::now();
                    let _ = app.emit(
                        "satz://audio-level",
                        serde_json::json!({
                            "session_id": session_id,
                            "channel": channel,
                            "rms": (rms * 1000.0).round() / 1000.0,
                            "paused": false,
                        }),
                    );
                }
                let i16_16k = resample_mono_to_16k_i16(&drained, src_rate);
                let bytes = i16_to_le_bytes(&i16_16k);
                let _ = post_pcm_chunk_to_sidecar(base_url, token, session_id, channel, &bytes);
            }
        }
    }

    // Flush trailing captured samples on stop unless paused
    if !paused_flag.load(Ordering::SeqCst) {
        let tail = shared_buf
            .lock()
            .map(|mut g| std::mem::take(&mut *g))
            .unwrap_or_default();
        if !tail.is_empty() {
            let i16_16k = resample_mono_to_16k_i16(&tail, src_rate);
            let bytes = i16_to_le_bytes(&i16_16k);
            let _ = post_pcm_chunk_to_sidecar(base_url, token, session_id, channel, &bytes);
        }
    } else if let Ok(mut g) = shared_buf.lock() {
        g.clear();
    }
    let _ = app.emit(
        "satz://audio-level",
        serde_json::json!({
            "session_id": session_id,
            "channel": channel,
            "rms": 0.0,
            "paused": false,
        }),
    );
}

fn spawn_cpal_input_worker(
    app: AppHandle,
    base_url: String,
    token: String,
    session_id: String,
    channel: String,
    use_default_output_loopback: bool,
    stop_flag: Arc<AtomicBool>,
    paused_flag: Arc<AtomicBool>,
) -> Result<JoinHandle<()>, String> {
    let host = cpal::default_host();
    let (device, supported_config) = if use_default_output_loopback {
        let dev = host
            .default_output_device()
            .ok_or_else(|| "No default audio output device for loopback.".to_string())?;
        let cfg = dev
            .default_output_config()
            .map_err(|e| format!("Default output config unavailable: {e}"))?;
        (dev, cfg)
    } else {
        let dev = host
            .default_input_device()
            .ok_or_else(|| "No default microphone device found.".to_string())?;
        let cfg = dev
            .default_input_config()
            .map_err(|e| format!("Default microphone config unavailable: {e}"))?;
        (dev, cfg)
    };

    let sample_format = supported_config.sample_format();
    let stream_cfg: cpal::StreamConfig = supported_config.into();
    let channels = stream_cfg.channels as usize;
    let src_rate = stream_cfg.sample_rate.0;

    let (tx_ready, rx_ready) = std::sync::mpsc::sync_channel::<Result<(), String>>(1);
    let stop_for_thread = stop_flag.clone();

    let jh = thread::Builder::new()
        .name(format!("satz-cpal-{channel}"))
        .spawn(move || {
            let shared_buf: Arc<Mutex<Vec<f32>>> = Arc::new(Mutex::new(Vec::new()));
            let buf_cb = shared_buf.clone();
            let stop_cb = stop_for_thread.clone();
            let paused_cb = paused_flag.clone();
            let err_fn = |err| {
                let _ = err;
            };

            let stream_res = match sample_format {
                cpal::SampleFormat::F32 => device.build_input_stream(
                    &stream_cfg,
                    move |data: &[f32], _| {
                        if stop_cb.load(Ordering::Relaxed) || paused_cb.load(Ordering::Relaxed) {
                            return;
                        }
                        let mono = downmix_to_mono_f32(data, channels);
                        if let Ok(mut g) = buf_cb.lock() {
                            g.extend_from_slice(&mono);
                        }
                    },
                    err_fn,
                    None,
                ),
                cpal::SampleFormat::I16 => device.build_input_stream(
                    &stream_cfg,
                    move |data: &[i16], _| {
                        if stop_cb.load(Ordering::Relaxed) || paused_cb.load(Ordering::Relaxed) {
                            return;
                        }
                        let f32s: Vec<f32> = data.iter().map(|&s| (s as f32) / 32768.0).collect();
                        let mono = downmix_to_mono_f32(&f32s, channels);
                        if let Ok(mut g) = buf_cb.lock() {
                            g.extend_from_slice(&mono);
                        }
                    },
                    err_fn,
                    None,
                ),
                cpal::SampleFormat::U16 => device.build_input_stream(
                    &stream_cfg,
                    move |data: &[u16], _| {
                        if stop_cb.load(Ordering::Relaxed) || paused_cb.load(Ordering::Relaxed) {
                            return;
                        }
                        let f32s: Vec<f32> =
                            data.iter().map(|&s| ((s as f32) - 32768.0) / 32768.0).collect();
                        let mono = downmix_to_mono_f32(&f32s, channels);
                        if let Ok(mut g) = buf_cb.lock() {
                            g.extend_from_slice(&mono);
                        }
                    },
                    err_fn,
                    None,
                ),
                other => {
                    let _ = tx_ready.send(Err(format!("Unsupported cpal format: {other:?}")));
                    return;
                }
            };

            let stream = match stream_res {
                Ok(s) => s,
                Err(e) => {
                    let _ = tx_ready.send(Err(format!("Failed to open audio stream: {e}")));
                    return;
                }
            };
            if let Err(e) = stream.play() {
                let _ = tx_ready.send(Err(format!("Failed to start audio stream: {e}")));
                return;
            }
            let _ = tx_ready.send(Ok(()));

            run_chunk_flush_loop(
                &app,
                &base_url,
                &token,
                &session_id,
                &channel,
                src_rate,
                &shared_buf,
                &stop_for_thread,
                &paused_flag,
                || {},
            );
            drop(stream);
        })
        .map_err(|e| format!("Failed to spawn audio thread: {e}"))?;

    match rx_ready.recv_timeout(Duration::from_secs(3)) {
        Ok(Ok(())) => Ok(jh),
        Ok(Err(e)) => {
            let _ = jh.join();
            Err(e)
        }
        Err(_) => {
            stop_flag.store(true, Ordering::SeqCst);
            let _ = jh.join();
            Err("Timed out initializing audio stream.".to_string())
        }
    }
}

#[cfg(windows)]
mod win_loopback {
    use super::*;
    use std::mem::{size_of, ManuallyDrop};
    use std::sync::Condvar;
    use windows::core::{Interface, HRESULT};
    use windows_core::implement;
    use windows::Win32::Foundation::RPC_E_CHANGED_MODE;
    use windows::Win32::Media::Audio::{
        ActivateAudioInterfaceAsync, AUDIOCLIENT_ACTIVATION_PARAMS,
        AUDIOCLIENT_ACTIVATION_PARAMS_0, AUDIOCLIENT_ACTIVATION_TYPE_PROCESS_LOOPBACK,
        AUDIOCLIENT_PROCESS_LOOPBACK_PARAMS, AUDCLNT_BUFFERFLAGS_SILENT,
        AUDCLNT_SHAREMODE_SHARED, AUDCLNT_STREAMFLAGS_LOOPBACK,
        IActivateAudioInterfaceAsyncOperation, IActivateAudioInterfaceCompletionHandler,
        IActivateAudioInterfaceCompletionHandler_Impl, IAudioCaptureClient, IAudioClient,
        PROCESS_LOOPBACK_MODE_INCLUDE_TARGET_PROCESS_TREE,
        VIRTUAL_AUDIO_DEVICE_PROCESS_LOOPBACK, WAVEFORMATEX,
    };
    use windows::Win32::System::Com::StructuredStorage::PROPVARIANT;
    use windows::Win32::System::Com::{
        CoInitializeEx, CoUninitialize, BLOB, COINIT_MULTITHREADED,
    };
    use windows::Win32::System::Variant::VT_BLOB;

    const WAVE_FORMAT_PCM_TAG: u16 = 1;

    #[implement(IActivateAudioInterfaceCompletionHandler)]
    struct ActivationHandler {
        signal: Arc<(Mutex<bool>, Condvar)>,
    }

    impl IActivateAudioInterfaceCompletionHandler_Impl for ActivationHandler_Impl {
        fn ActivateCompleted(
            &self,
            _activateoperation: windows_core::Ref<'_, IActivateAudioInterfaceAsyncOperation>,
        ) -> windows::core::Result<()> {
            let (lock, cv) = &*self.signal;
            if let Ok(mut done) = lock.lock() {
                *done = true;
                cv.notify_all();
            }
            Ok(())
        }
    }

    pub fn spawn_wasapi_process_loopback(
        app: AppHandle,
        base_url: String,
        token: String,
        session_id: String,
        stop_flag: Arc<AtomicBool>,
        paused_flag: Arc<AtomicBool>,
    ) -> Result<JoinHandle<()>, String> {
        let (tx_ready, rx_ready) = std::sync::mpsc::sync_channel::<Result<(), String>>(1);
        let stop_for_thread = stop_flag.clone();

        let jh = thread::Builder::new()
            .name("satz-wasapi-proc-loopback".to_string())
            .spawn(move || unsafe {
                let hr_com = CoInitializeEx(None, COINIT_MULTITHREADED);
                let did_com_init = hr_com.is_ok() || hr_com != RPC_E_CHANGED_MODE;

                let res_client: Result<(IAudioClient, IAudioCaptureClient), String> = (|| {
                    let signal = Arc::new((Mutex::new(false), Condvar::new()));

                    let mut act_params = AUDIOCLIENT_ACTIVATION_PARAMS {
                        ActivationType: AUDIOCLIENT_ACTIVATION_TYPE_PROCESS_LOOPBACK,
                        Anonymous: AUDIOCLIENT_ACTIVATION_PARAMS_0 {
                            ProcessLoopbackParams: AUDIOCLIENT_PROCESS_LOOPBACK_PARAMS {
                                TargetProcessId: std::process::id(),
                                ProcessLoopbackMode:
                                    PROCESS_LOOPBACK_MODE_INCLUDE_TARGET_PROCESS_TREE,
                            },
                        },
                    };

                    let mut prop_var = PROPVARIANT::default();
                    {
                        let inner = &mut prop_var.Anonymous.Anonymous;
                        inner.vt = VT_BLOB;
                        inner.Anonymous.blob = BLOB {
                            cbSize: size_of::<AUDIOCLIENT_ACTIVATION_PARAMS>() as u32,
                            pBlobData: (&mut act_params as *mut AUDIOCLIENT_ACTIVATION_PARAMS)
                                .cast::<u8>(),
                        };
                    }
                    // Prevent PROPVARIANT Drop from calling CoTaskMemFree on stack `act_params`.
                    let prop_wrap = ManuallyDrop::new(prop_var);

                    let handler: IActivateAudioInterfaceCompletionHandler = ActivationHandler {
                        signal: signal.clone(),
                    }
                    .into();
                    let op = ActivateAudioInterfaceAsync(
                        VIRTUAL_AUDIO_DEVICE_PROCESS_LOOPBACK,
                        &IAudioClient::IID,
                        Some(&*prop_wrap as *const PROPVARIANT),
                        &handler,
                    )
                    .map_err(|e| format!("ActivateAudioInterfaceAsync failed: {e}"))?;

                    {
                        let (lock, cv) = &*signal;
                        let guard = lock.lock().unwrap();
                        let _ = cv.wait_timeout_while(guard, Duration::from_millis(2000), |d| !*d);
                    }
                    let mut activate_hr = HRESULT(0);
                    let mut punk = None;
                    op.GetActivateResult(&mut activate_hr, &mut punk)
                        .map_err(|e| format!("GetActivateResult failed: {e}"))?;
                    activate_hr
                        .ok()
                        .map_err(|e| format!("Process loopback activation rejected: {e}"))?;
                    let unk = punk.ok_or_else(|| "Missing activated audio client".to_string())?;
                    let audio_client: IAudioClient = unk
                        .cast()
                        .map_err(|e| format!("IAudioClient cast failed: {e}"))?;

                    let wfx = WAVEFORMATEX {
                        wFormatTag: WAVE_FORMAT_PCM_TAG,
                        nChannels: 1,
                        nSamplesPerSec: TARGET_SAMPLE_RATE,
                        nAvgBytesPerSec: TARGET_SAMPLE_RATE * 2,
                        nBlockAlign: 2,
                        wBitsPerSample: 16,
                        cbSize: 0,
                    };
                    audio_client
                        .Initialize(
                            AUDCLNT_SHAREMODE_SHARED,
                            AUDCLNT_STREAMFLAGS_LOOPBACK,
                            2_000_000,
                            0,
                            &wfx,
                            None,
                        )
                        .map_err(|e| format!("IAudioClient::Initialize failed: {e}"))?;

                    let cap_client: IAudioCaptureClient = audio_client
                        .GetService()
                        .map_err(|e| format!("IAudioCaptureClient GetService failed: {e}"))?;
                    audio_client
                        .Start()
                        .map_err(|e| format!("IAudioClient::Start failed: {e}"))?;
                    Ok((audio_client, cap_client))
                })();

                let (audio_client, cap_client) = match res_client {
                    Ok(pair) => {
                        let _ = tx_ready.send(Ok(()));
                        pair
                    }
                    Err(e) => {
                        let _ = tx_ready.send(Err(e));
                        if did_com_init {
                            CoUninitialize();
                        }
                        return;
                    }
                };

                let shared_buf: Arc<Mutex<Vec<f32>>> = Arc::new(Mutex::new(Vec::new()));
                run_chunk_flush_loop(
                    &app,
                    &base_url,
                    &token,
                    &session_id,
                    "system",
                    TARGET_SAMPLE_RATE,
                    &shared_buf,
                    &stop_for_thread,
                    &paused_flag,
                    || {
                        let paused = paused_flag.load(Ordering::Relaxed);
                        loop {
                            let pkt_frames = match cap_client.GetNextPacketSize() {
                                Ok(n) if n > 0 => n,
                                _ => break,
                            };
                            let mut data_ptr: *mut u8 = std::ptr::null_mut();
                            let mut frames_read: u32 = 0;
                            let mut flags: u32 = 0;
                            if cap_client
                                .GetBuffer(
                                    &mut data_ptr,
                                    &mut frames_read,
                                    &mut flags,
                                    None,
                                    None,
                                )
                                .is_err()
                            {
                                break;
                            }
                            if !paused && frames_read > 0 {
                                if (flags & (AUDCLNT_BUFFERFLAGS_SILENT.0 as u32)) != 0
                                    || data_ptr.is_null()
                                {
                                    if let Ok(mut g) = shared_buf.lock() {
                                        g.extend(std::iter::repeat(0.0f32).take(frames_read as usize));
                                    }
                                } else {
                                    let i16_slice = std::slice::from_raw_parts(
                                        data_ptr.cast::<i16>(),
                                        frames_read as usize,
                                    );
                                    if let Ok(mut g) = shared_buf.lock() {
                                        g.extend(i16_slice.iter().map(|&s| (s as f32) / 32768.0));
                                    }
                                }
                            } else {
                                let _ = pkt_frames;
                            }
                            let _ = cap_client.ReleaseBuffer(frames_read);
                        }
                    },
                );

                let _ = audio_client.Stop();
                drop(cap_client);
                drop(audio_client);
                if did_com_init {
                    CoUninitialize();
                }
            })
            .map_err(|e| format!("Failed to spawn process loopback thread: {e}"))?;

        match rx_ready.recv_timeout(Duration::from_secs(3)) {
            Ok(Ok(())) => Ok(jh),
            Ok(Err(e)) => {
                let _ = jh.join();
                Err(e)
            }
            Err(_) => {
                stop_flag.store(true, Ordering::SeqCst);
                let _ = jh.join();
                Err("Timed out starting Windows WASAPI process loopback.".to_string())
            }
        }
    }
}

#[cfg(target_os = "macos")]
fn probe_macos_tap_symbol() -> bool {
    use std::ffi::{c_char, c_void};
    extern "C" {
        fn dlopen(filename: *const c_char, flag: i32) -> *mut c_void;
        fn dlsym(handle: *mut c_void, symbol: *const c_char) -> *mut c_void;
        fn dlclose(handle: *mut c_void) -> i32;
    }
    const RTLD_LAZY: i32 = 0x1;
    unsafe {
        let handle = dlopen(
            c"/System/Library/Frameworks/CoreAudio.framework/CoreAudio".as_ptr(),
            RTLD_LAZY,
        );
        if handle.is_null() {
            return false;
        }
        let sym = dlsym(handle, c"AudioHardwareCreateProcessTap".as_ptr());
        let has_class = objc2::runtime::AnyClass::get(c"CATapDescription").is_some();
        dlclose(handle);
        !sym.is_null() && has_class
    }
}

fn detect_system_audio_capability(host: &cpal::Host) -> (bool, String, String) {
    #[cfg(windows)]
    {
        if host.default_output_device().is_some() {
            return (
                true,
                "wasapi_process_loopback".to_string(),
                "Windows WASAPI browser-process loopback ready (default render loopback fallback available)."
                    .to_string(),
            );
        }
        return (
            false,
            "mic_only_fallback".to_string(),
            "No Windows playback audio endpoint detected; recording microphone only.".to_string(),
        );
    }
    #[cfg(target_os = "macos")]
    {
        let _ = host;
        if probe_macos_tap_symbol() {
            return (
                false,
                "mic_only_fallback".to_string(),
                "CoreAudio Process Tap framework detected; falling back to microphone-only until aggregate tap permission is active."
                    .to_string(),
            );
        }
        return (
            false,
            "mic_only_fallback".to_string(),
            "macOS tab audio loopback requires macOS 14.2+ Audio Capture permission; recording microphone only."
                .to_string(),
        );
    }
    #[cfg(not(any(windows, target_os = "macos")))]
    {
        if host.default_output_device().is_some() {
            return (
                true,
                "cpal_output_loopback".to_string(),
                "System playback loopback available.".to_string(),
            );
        }
        (
            false,
            "mic_only_fallback".to_string(),
            "System loopback unavailable; recording microphone only.".to_string(),
        )
    }
}

fn spawn_system_loopback_worker(
    app: AppHandle,
    base_url: String,
    token: String,
    session_id: String,
    stop_flag: Arc<AtomicBool>,
    paused_flag: Arc<AtomicBool>,
) -> (Option<JoinHandle<()>>, String, String) {
    #[cfg(windows)]
    {
        if let Ok(jh) = win_loopback::spawn_wasapi_process_loopback(
            app.clone(),
            base_url.clone(),
            token.clone(),
            session_id.clone(),
            stop_flag.clone(),
            paused_flag.clone(),
        ) {
            return (
                Some(jh),
                "wasapi_process_loopback".to_string(),
                "Capturing browser process tree audio.".to_string(),
            );
        }
        if let Ok(jh) = spawn_cpal_input_worker(
            app,
            base_url,
            token,
            session_id,
            "system".to_string(),
            true,
            stop_flag,
            paused_flag,
        ) {
            return (
                Some(jh),
                "wasapi_default_loopback".to_string(),
                "Capturing default speaker loopback audio.".to_string(),
            );
        }
        return (
            None,
            "mic_only_fallback".to_string(),
            "Tab/system audio loopback could not be started; recording microphone only.".to_string(),
        );
    }
    #[cfg(target_os = "macos")]
    {
        let _ = (app, base_url, token, session_id, stop_flag, paused_flag);
        return (
            None,
            "mic_only_fallback".to_string(),
            "Tab audio capture is mic-only on this macOS build; recording your microphone cleanly."
                .to_string(),
        );
    }
    #[cfg(not(any(windows, target_os = "macos")))]
    {
        if let Ok(jh) = spawn_cpal_input_worker(
            app,
            base_url,
            token,
            session_id,
            "system".to_string(),
            true,
            stop_flag,
            paused_flag,
        ) {
            return (
                Some(jh),
                "cpal_output_loopback".to_string(),
                "Capturing output loopback audio.".to_string(),
            );
        }
        (
            None,
            "mic_only_fallback".to_string(),
            "System audio loopback unavailable; recording microphone only.".to_string(),
        )
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_downmix_and_resample_48k_stereo_to_16k_mono_i16() {
        // Generate 0.1s (4800 frames) of 48kHz stereo 440Hz tone (left=+val, right=+val)
        let src_rate = 48_000u32;
        let frames = 4_800usize;
        let mut stereo = Vec::with_capacity(frames * 2);
        for i in 0..frames {
            let t = (i as f32) / (src_rate as f32);
            let s = (2.0 * std::f32::consts::PI * 440.0 * t).sin() * 0.5;
            stereo.push(s);
            stereo.push(s);
        }
        let mono = downmix_to_mono_f32(&stereo, 2);
        assert_eq!(mono.len(), frames);
        let rms = compute_rms_f32(&mono);
        assert!(rms > 0.30 && rms < 0.40, "unexpected rms: {rms}");

        let resampled = resample_mono_to_16k_i16(&mono, src_rate);
        assert_eq!(resampled.len(), 1_600);
        let bytes = i16_to_le_bytes(&resampled);
        assert_eq!(bytes.len(), 3_200);
    }

    #[test]
    fn test_resample_44100_to_16000_length_and_bounds() {
        let mono = vec![0.25f32; 44_100];
        let out = resample_mono_to_16k_i16(&mono, 44_100);
        assert_eq!(out.len(), 16_000);
        for &s in &out {
            assert!((s - 8192).abs() <= 2);
        }
    }

    #[test]
    fn test_parse_loopback_host_port() {
        let (hp, addr) = parse_loopback_host_port("http://127.0.0.1:8020/").unwrap();
        assert_eq!(hp, "127.0.0.1:8020");
        assert_eq!(addr.port(), 8020);
    }
}
