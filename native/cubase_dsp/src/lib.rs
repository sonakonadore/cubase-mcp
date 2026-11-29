//! In-process audio kernels. The Python caller owns all input and output buffers.
use std::slice;

const TRUE_PEAK_TAPS: usize = 12;
const TRUE_PEAK_PHASES: usize = 3;

#[no_mangle]
pub extern "C" fn cubase_dsp_version() -> u32 {
    1
}

fn true_peak<const CHANNELS: usize>(samples: &[f32], kernels: &[f64]) -> f64 {
    let frames = samples.len() / CHANNELS;
    let mut peak = 0.0_f64;
    for &sample in samples {
        if sample.is_nan() {
            return f64::NAN;
        }
        peak = peak.max(f64::from(sample.abs()));
    }
    if peak.is_infinite() {
        return peak;
    }
    for kernel in kernels.chunks_exact(TRUE_PEAK_TAPS) {
        // NumPy's even-length "same" convolution picks full-output samples
        // starting at tap 5. Reverse the kernel for a forward scan of the input.
        let first_full = TRUE_PEAK_TAPS / 2;
        let last_full = frames - (TRUE_PEAK_TAPS / 2 - 1);

        for frame in (0..first_full).chain(last_full..frames) {
            let end = frame + first_full - 1;
            let first_tap = end.saturating_sub(frames - 1);
            let last_tap = end.min(TRUE_PEAK_TAPS - 1);
            for channel in 0..CHANNELS {
                let mut value = 0.0;
                for (tap, &coefficient) in
                    kernel.iter().enumerate().take(last_tap + 1).skip(first_tap)
                {
                    let sample_frame = end - tap;
                    value += f64::from(samples[sample_frame * CHANNELS + channel]) * coefficient;
                }
                peak = peak.max(value.abs());
            }
        }

        // In the interior each window contains exactly twelve frames. Sweep
        // the interleaved channels together to reuse the coefficient loads.
        let mut reversed = [0.0; TRUE_PEAK_TAPS];
        for (dest, &source) in reversed.iter_mut().zip(kernel.iter().rev()) {
            *dest = source;
        }
        for window in samples.windows(TRUE_PEAK_TAPS * CHANNELS).step_by(CHANNELS) {
            let mut value = [0.0; CHANNELS];
            for (samples, &coefficient) in window.chunks_exact(CHANNELS).zip(&reversed) {
                for (out, &sample) in value.iter_mut().zip(samples) {
                    *out += f64::from(sample) * coefficient;
                }
            }
            for sum in value {
                peak = peak.max(sum.abs());
            }
        }
    }
    peak
}

/// Return the largest sample or interpolated peak with the supplied kernels.
///
/// # Safety
/// `input` must hold `frames * channels` interleaved floats and `kernels`
/// must hold three consecutive sets of twelve doubles.
#[no_mangle]
pub unsafe extern "C" fn cubase_true_peak(
    input: *const f32,
    frames: usize,
    channels: usize,
    kernels: *const f64,
) -> f64 {
    if input.is_null()
        || kernels.is_null()
        || frames < TRUE_PEAK_TAPS
        || !(1..=2).contains(&channels)
    {
        return f64::NAN;
    }
    let Some(len) = frames.checked_mul(channels) else {
        return f64::NAN;
    };
    let samples = unsafe { slice::from_raw_parts(input, len) };
    let kernels = unsafe { slice::from_raw_parts(kernels, TRUE_PEAK_TAPS * TRUE_PEAK_PHASES) };
    if channels == 1 {
        true_peak::<1>(samples, kernels)
    } else {
        true_peak::<2>(samples, kernels)
    }
}
