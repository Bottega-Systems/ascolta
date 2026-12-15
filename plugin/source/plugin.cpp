// Ascolta Bridge — a VST3 that analyses nothing and changes nothing.
//
// It passes audio through untouched and copies it into shared memory, where the
// Ascolta application picks it up as a capture device. All the analysis stays in
// Python, on the other side of the process boundary, where it can be developed and
// tested without a DAW in the loop.
//
// The design rule for everything in process(): no allocation, no locks, no syscalls,
// no logging. If the shared memory is unavailable we simply carry on passing audio.
// A plugin that stalls a host's audio thread is worse than a plugin that does nothing.

#include "bridge_shm.h"
#include "version.h"

#include "public.sdk/source/main/pluginfactory.h"
#include "public.sdk/source/vst/vstaudioeffect.h"
#include "public.sdk/source/vst/vsteditcontroller.h"
#include "pluginterfaces/vst/ivstaudioprocessor.h"
#include "pluginterfaces/vst/ivstevents.h"

#include <algorithm>

using namespace Steinberg;
using namespace Steinberg::Vst;

namespace ascolta {

static const FUID kProcessorUID(0x4A7F21C0, 0x8E4B4D2A, 0x9C1F60B3, 0x5D8E7A11);
static const FUID kControllerUID(0x4A7F21C1, 0x8E4B4D2A, 0x9C1F60B3, 0x5D8E7A11);

// ------------------------------------------------------------------- processor

class BridgeProcessor : public AudioEffect {
public:
    BridgeProcessor() { setControllerClass(kControllerUID); }

    static FUnknown* createInstance(void*) {
        return static_cast<IAudioProcessor*>(new BridgeProcessor());
    }

    tresult PLUGIN_API initialize(FUnknown* context) SMTG_OVERRIDE {
        tresult result = AudioEffect::initialize(context);
        if (result != kResultOk) return result;
        addAudioInput(STR16("Stereo In"), SpeakerArr::kStereo);
        addAudioOutput(STR16("Stereo Out"), SpeakerArr::kStereo);
        return kResultOk;
    }

    tresult PLUGIN_API terminate() SMTG_OVERRIDE {
        publisher_.close();
        return AudioEffect::terminate();
    }

    // Accept any channel count the host offers, mono through to surround, and mirror
    // it on the output. Refusing arrangements is how a utility plugin ends up unable
    // to sit on half the channels in a project.
    tresult PLUGIN_API setBusArrangements(SpeakerArrangement* inputs, int32 numIns,
                                          SpeakerArrangement* outputs,
                                          int32 numOuts) SMTG_OVERRIDE {
        if (numIns != 1 || numOuts != 1 || inputs[0] != outputs[0]) {
            return kResultFalse;
        }
        const int32 count = SpeakerArr::getChannelCount(inputs[0]);
        if (count < 1 || count > 8) return kResultFalse;
        // Remembered here rather than queried later: the host always negotiates the
        // arrangement before activating, and this is the one place the answer is
        // unambiguous without reaching into the bus objects.
        channels_ = static_cast<uint32_t>(count);
        return AudioEffect::setBusArrangements(inputs, numIns, outputs, numOuts);
    }

    tresult PLUGIN_API canProcessSampleSize(int32 symbolicSampleSize) SMTG_OVERRIDE {
        // 32-bit only. A host running in 64-bit gets a polite no and converts, which
        // costs nothing here and saves a second code path through the hot loop.
        return symbolicSampleSize == kSample32 ? kResultTrue : kResultFalse;
    }

    tresult PLUGIN_API setActive(TBool state) SMTG_OVERRIDE {
        if (state) {
            const uint32_t rate = static_cast<uint32_t>(processSetup.sampleRate);
            // Mapping shared memory is a syscall, so it happens here -- setActive is
            // called from the main thread, never from the audio thread.
            publisher_.open(channels_, rate > 0 ? rate : 48000u);
        } else {
            publisher_.close();
        }
        return AudioEffect::setActive(state);
    }

    tresult PLUGIN_API process(ProcessData& data) SMTG_OVERRIDE {
        if (data.numInputs == 0 || data.numOutputs == 0) {
            publisher_.beat();
            return kResultOk;
        }

        AudioBusBuffers& in = data.inputs[0];
        AudioBusBuffers& out = data.outputs[0];
        const int32 channels = std::min(in.numChannels, out.numChannels);
        const int32 frames = data.numSamples;

        // Pass through first: whatever else happens, the DAW's audio is correct.
        for (int32 channel = 0; channel < channels; ++channel) {
            if (in.channelBuffers32[channel] != out.channelBuffers32[channel]) {
                std::memcpy(out.channelBuffers32[channel],
                            in.channelBuffers32[channel],
                            static_cast<size_t>(frames) * sizeof(float));
            }
        }
        out.silenceFlags = in.silenceFlags;

        if (frames > 0) {
            publisher_.publish(in.channelBuffers32, frames,
                               static_cast<uint32_t>(channels));
        } else {
            publisher_.beat();
        }
        return kResultOk;
    }

private:
    Publisher publisher_;
    uint32_t channels_ = 2;
};

// ------------------------------------------------------------------ controller

// No parameters and no editor: the host draws a generic (empty) panel. Everything the
// user configures lives in Ascolta itself, which is where they are already looking.
class BridgeController : public EditController {
public:
    static FUnknown* createInstance(void*) {
        return static_cast<IEditController*>(new BridgeController());
    }
};

}  // namespace ascolta

// -------------------------------------------------------------------- factory

BEGIN_FACTORY_DEF("Analog Coyote", "https://github.com/Bottega-Systems/ascolta", "")

DEF_CLASS2(INLINE_UID_FROM_FUID(ascolta::kProcessorUID),
           PClassInfo::kManyInstances, kVstAudioEffectClass, "Ascolta Bridge",
           Vst::kDistributable, Vst::PlugType::kAnalyzer, ASCOLTA_VERSION_STRING,
           kVstVersionString, ascolta::BridgeProcessor::createInstance)

DEF_CLASS2(INLINE_UID_FROM_FUID(ascolta::kControllerUID),
           PClassInfo::kManyInstances, kVstComponentControllerClass,
           "Ascolta Bridge Controller", 0, "", ASCOLTA_VERSION_STRING,
           kVstVersionString, ascolta::BridgeController::createInstance)

END_FACTORY
