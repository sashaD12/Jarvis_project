use base64::{engine::general_purpose::STANDARD, Engine};
use cpal::{
    traits::{DeviceTrait, HostTrait, StreamTrait},
    FromSample, SampleFormat, SizedSample,
};
use serde_json::{json, Value};
use std::{
    sync::mpsc::{self, Receiver, SyncSender},
    time::Duration,
};
use tauri::{AppHandle, Emitter};

static DROPPED: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);

fn send_frame<T>(sender: &SyncSender<T>, frame: T) {
    if let Err(mpsc::TrySendError::Full(_)) = sender.try_send(frame) {
        DROPPED.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
    }
}

pub fn devices() -> Vec<String> {
    cpal::default_host()
        .input_devices()
        .into_iter()
        .flatten()
        .filter_map(|device| device.name().ok())
        .collect()
}

struct Converter {
    rate: u32,
    phase: u32,
    sum: f32,
    count: u32,
    frame: Vec<i16>,
    previous: f32,
    high: f32,
}

impl Converter {
    fn new(rate: u32) -> Self {
        Self {
            rate,
            phase: 0,
            sum: 0.,
            count: 0,
            frame: Vec::with_capacity(512),
            previous: 0.,
            high: 0.,
        }
    }

    fn push(&mut self, sample: f32, tx: &SyncSender<Vec<i16>>) {
        self.sum += sample;
        self.count += 1;
        self.phase += 16000;
        if self.phase < self.rate {
            return;
        }
        let mono = self.sum / self.count as f32;
        self.sum = 0.;
        self.count = 0;
        while self.phase >= self.rate {
            self.phase -= self.rate;
            self.high = mono - self.previous + 0.97 * self.high;
            self.previous = mono;
            self.frame.push((self.high * 32767.) as i16);
            if self.frame.len() == 512 {
                send_frame(
                    &tx,
                    std::mem::replace(&mut self.frame, Vec::with_capacity(512)),
                );
            }
        }
    }
}

fn stream<T: SizedSample>(
    device: &cpal::Device,
    config: &cpal::StreamConfig,
    tx: SyncSender<Vec<i16>>,
) -> Result<cpal::Stream, cpal::BuildStreamError>
where
    f32: FromSample<T>,
{
    let mut converter = Converter::new(config.sample_rate.0);
    let channels = config.channels as usize;
    let errors = tx.clone();
    device.build_input_stream(
        config,
        move |data: &[T], _| {
            for samples in data.chunks_exact(channels) {
                let mono =
                    samples.iter().map(|s| s.to_sample::<f32>()).sum::<f32>() / channels as f32;
                converter.push(mono, &tx);
            }
        },
        move |_| {
            let _ = errors.try_send(Vec::new());
        },
        None,
    )
}

fn open(name: &str, tx: SyncSender<Vec<i16>>) -> Result<cpal::Stream, Box<dyn std::error::Error>> {
    let host = cpal::default_host();
    let device = if name.is_empty() {
        host.default_input_device()
    } else {
        host.input_devices()?
            .find(|d| d.name().ok().as_deref() == Some(name))
    }
    .ok_or("Мікрофон недоступний")?;
    let format = device.default_input_config()?;
    let config = format.config();
    let input = match format.sample_format() {
        SampleFormat::F32 => stream::<f32>(&device, &config, tx),
        SampleFormat::I16 => stream::<i16>(&device, &config, tx),
        SampleFormat::I32 => stream::<i32>(&device, &config, tx),
        SampleFormat::U16 => stream::<u16>(&device, &config, tx),
        _ => return Err("Непідтримуваний формат мікрофона".into()),
    }?;
    input.play()?;
    Ok(input)
}

pub fn run(app: AppHandle, states: Receiver<Value>, input: SyncSender<Value>) {
    let debug = std::env::var("JARVIS_DEBUG").as_deref() == Ok("1");
    let mut reported = 0;
    let mut state = match states.recv() {
        Ok(s) => s,
        Err(_) => return,
    };
    loop {
        if state["state"] != "listening" {
            match states.recv() {
                Ok(s) => state = s,
                Err(_) => return,
            }
            continue;
        }
        let (tx, rx) = mpsc::sync_channel(10);
        let error = match open(state["device"].as_str().unwrap_or(""), tx) {
            Ok(_stream) => {
                if input
                    .send(json!({"kind":"mic_reset","epoch":state["epoch"]}))
                    .is_err()
                {
                    return;
                }
                let _ = app.emit("jarvis", json!({"kind":"mic","ok":true}));
                let mut tick = 0;
                loop {
                    match states.try_recv() {
                        Ok(s) => {
                            state = s;
                            break None;
                        }
                        Err(mpsc::TryRecvError::Disconnected) => return,
                        Err(_) => {}
                    }
                    let Ok(frame) = rx.recv_timeout(Duration::from_millis(500)) else {
                        break Some("Немає аудіоданих".to_owned());
                    };
                    if frame.is_empty() {
                        break Some("Збій аудіопотоку. Повторюю підключення".to_owned());
                    }
                    tick += 1;
                    if tick % 3 == 0 {
                        let rms =
                            (frame.iter().map(|n| (*n as f32).powi(2)).sum::<f32>() / 512.).sqrt();
                        let _ = app.emit(
                            "jarvis",
                            json!({"kind":"level","value":(rms/5000.).min(1.)}),
                        );
                    }
                    let bytes: Vec<u8> = frame.iter().flat_map(|s| s.to_le_bytes()).collect();
                    if debug && tick % 32 == 0 {
                        let count = DROPPED.load(std::sync::atomic::Ordering::Relaxed);
                        if count > reported {
                            reported = count;
                            let _ = app.emit("jarvis", json!({"kind":"dropped","count":count}));
                        }
                    }
                    send_frame(
                        &input,
                        json!({"kind":"audio","pcm":STANDARD.encode(bytes),"epoch":state["epoch"]}),
                    );
                }
            }
            Err(e) => Some(e.to_string()),
        };
        if let Some(text) = error {
            let _ = app.emit("jarvis", json!({"kind":"mic","ok":false,"text":text}));
            match states.recv_timeout(Duration::from_secs(3)) {
                Ok(s) => state = s,
                Err(mpsc::RecvTimeoutError::Disconnected) => return,
                Err(_) => {}
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn full_queue_counts_dropped_frames() {
        let (tx, rx) = mpsc::sync_channel(1);
        let before = DROPPED.load(std::sync::atomic::Ordering::Relaxed);
        send_frame(&tx, 1);
        send_frame(&tx, 2);
        assert_eq!(rx.recv().unwrap(), 1);
        assert_eq!(
            DROPPED.load(std::sync::atomic::Ordering::Relaxed),
            before + 1
        );
    }

    #[test]
    fn frame_rate() {
        for rate in [8000, 16000, 44100, 48000] {
            let (tx, rx) = mpsc::sync_channel(32);
            let mut converter = Converter::new(rate);
            for _ in 0..rate {
                converter.push(0., &tx);
            }
            assert_eq!(
                rx.try_iter().flatten().count() + converter.frame.len(),
                16000
            );
        }
    }
}
