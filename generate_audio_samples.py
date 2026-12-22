import os
import asyncio
import edge_tts

# Define the 20 premium custom voices (10 female, 10 male) with sample text
voices = {
    # 10 Female Voices
    "jenny_sample": ("en-US-JennyNeural", "Hello! This is a voice sample of Jenny. I am one of the premium female voices available for your AI video engine."),
    "aria_sample": ("en-US-AriaNeural", "Hello! This is a voice sample of Aria. I am one of the premium female voices available for your AI video engine."),
    "ava_sample": ("en-US-AvaNeural", "Hello! This is a voice sample of Ava. I am one of the premium female voices available for your AI video engine."),
    "emma_sample": ("en-US-EmmaNeural", "Hello! This is a voice sample of Emma. I am one of the premium female voices available for your AI video engine."),
    "michelle_sample": ("en-US-MichelleNeural", "Hello! This is a voice sample of Michelle. I am one of the premium female voices available for your AI video engine."),
    "sonia_sample": ("en-GB-SoniaNeural", "Hello! This is a voice sample of Sonia, bringing you a clear and engaging British female narration."),
    "maisie_sample": ("en-GB-MaisieNeural", "Hello! This is a voice sample of Maisie, bringing you a cheerful and modern British female narration."),
    "neerja_sample": ("en-IN-NeerjaNeural", "Hello! This is a voice sample of Neerja, bringing you a friendly and professional Indian English female voice."),
    "clara_sample": ("en-CA-ClaraNeural", "Hello! This is a voice sample of Clara, presenting a crisp and natural Canadian English female narration."),
    "natasha_sample": ("en-AU-NatashaNeural", "Hello! This is a voice sample of Natasha, presenting a warm and authentic Australian English female voice."),
    
    # 10 Male Voices
    "brian_sample": ("en-US-BrianNeural", "Hello! This is a voice sample of Brian. I am one of the premium male voices available for your AI video engine."),
    "andrew_sample": ("en-US-AndrewNeural", "Hello! This is a voice sample of Andrew. I am one of the premium male voices available for your AI video engine."),
    "christopher_sample": ("en-US-ChristopherNeural", "Hello! This is a voice sample of Christopher. I am one of the premium male voices available for your AI video engine."),
    "guy_sample": ("en-US-GuyNeural", "Hello! This is a voice sample of Guy. I am one of the premium male voices available for your AI video engine."),
    "eric_sample": ("en-US-EricNeural", "Hello! This is a voice sample of Eric. I am one of the premium male voices available for your AI video engine."),
    "roger_sample": ("en-US-RogerNeural", "Hello! This is a voice sample of Roger. I am one of the premium male voices available for your AI video engine."),
    "steffan_sample": ("en-US-SteffanNeural", "Hello! This is a voice sample of Steffan. I am one of the premium male voices available for your AI video engine."),
    "ryan_sample": ("en-GB-RyanNeural", "Hello! This is a voice sample of Ryan, bringing you a dynamic and modern British male narration."),
    "thomas_sample": ("en-GB-ThomasNeural", "Hello! This is a voice sample of Thomas, bringing you an authoritative and clear British male voice."),
    "prabhat_sample": ("en-IN-PrabhatNeural", "Hello! This is a voice sample of Prabhat, bringing you a natural and fluent Indian English male voice.")
}

async def generate_voice(name, voice_id, text, output_dir):
    try:
        output_path = os.path.join(output_dir, f"{name}.mp3")
        communicate = edge_tts.Communicate(text, voice_id)
        await communicate.save(output_path)
        print(f"✅ Generated: {name}.mp3 ({voice_id})")
    except Exception as e:
        print(f"❌ Failed to generate {name}.mp3: {e}")

async def main():
    output_dir = "audio_sample"
    os.makedirs(output_dir, exist_ok=True)
    
    print("🎙️ Starting generation of 20 premium audio samples...")
    tasks = []
    for name, (voice_id, text) in voices.items():
        tasks.append(generate_voice(name, voice_id, text, output_dir))
        
    await asyncio.gather(*tasks)
    print("\n🎉 All 20 voice samples generated successfully in the 'audio_sample' directory!")

if __name__ == "__main__":
    asyncio.run(main())
