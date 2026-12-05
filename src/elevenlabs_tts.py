"""
ElevenLabs Text-to-Speech Module
Handles streaming TTS with custom/cloned voices
"""
import asyncio
import aiohttp
from typing import AsyncGenerator, Optional
import base64

import sys
sys.path.append('..')
from config.settings import settings


class ElevenLabsTTS:
    """Streaming Text-to-Speech using ElevenLabs"""
    
    def __init__(self):
        self.api_key = settings.ELEVENLABS_API_KEY
        self.voice_id = settings.ELEVENLABS_VOICE_ID
        self.model = settings.TTS_MODEL
        self.base_url = "https://api.elevenlabs.io/v1"
        
    async def synthesize_stream(self, text: str) -> AsyncGenerator[bytes, None]:
        """
        Stream audio synthesis from text
        
        Args:
            text: Text to convert to speech
            
        Yields:
            Audio chunks in mulaw format (for Twilio compatibility)
        """
        url = f"{self.base_url}/text-to-speech/{self.voice_id}/stream"
        
        headers = {
            "xi-api-key": self.api_key,
            "Content-Type": "application/json",
            "Accept": "audio/mpeg"  # Get MP3, will convert to mulaw
        }
        
        payload = {
            "text": text,
            "model_id": self.model,
            "voice_settings": {
                "stability": settings.TTS_STABILITY,
                "similarity_boost": settings.TTS_SIMILARITY_BOOST
            },
            "output_format": "ulaw_8000"  # Twilio-compatible format
        }
        
        async with aiohttp.ClientSession() as session:
            async with session.post(url, json=payload, headers=headers) as response:
                if response.status == 200:
                    async for chunk in response.content.iter_chunked(1024):
                        yield chunk
                else:
                    error = await response.text()
                    print(f"❌ ElevenLabs error: {response.status} - {error}")
                    
    async def synthesize(self, text: str) -> Optional[bytes]:
        """
        Synthesize complete audio from text
        
        Args:
            text: Text to convert to speech
            
        Returns:
            Complete audio data or None on error
        """
        chunks = []
        async for chunk in self.synthesize_stream(text):
            chunks.append(chunk)
        
        if chunks:
            return b''.join(chunks)
        return None
    
    async def get_voices(self) -> list:
        """Get list of available voices"""
        url = f"{self.base_url}/voices"
        headers = {"xi-api-key": self.api_key}
        
        async with aiohttp.ClientSession() as session:
            async with session.get(url, headers=headers) as response:
                if response.status == 200:
                    data = await response.json()
                    return data.get('voices', [])
                return []
                
    async def clone_voice(self, name: str, audio_files: list[str]) -> Optional[str]:
        """
        Clone a voice from audio samples
        
        Args:
            name: Name for the cloned voice
            audio_files: List of paths to audio sample files
            
        Returns:
            Voice ID of cloned voice or None on error
        """
        url = f"{self.base_url}/voices/add"
        headers = {"xi-api-key": self.api_key}
        
        data = aiohttp.FormData()
        data.add_field('name', name)
        
        for i, file_path in enumerate(audio_files):
            with open(file_path, 'rb') as f:
                data.add_field(
                    f'files',
                    f.read(),
                    filename=f'sample_{i}.mp3',
                    content_type='audio/mpeg'
                )
        
        async with aiohttp.ClientSession() as session:
            async with session.post(url, data=data, headers=headers) as response:
                if response.status == 200:
                    result = await response.json()
                    voice_id = result.get('voice_id')
                    print(f"✅ Voice cloned! ID: {voice_id}")
                    return voice_id
                else:
                    error = await response.text()
                    print(f"❌ Clone error: {response.status} - {error}")
                    return None


# Standalone test
async def test_tts():
    """Test ElevenLabs TTS"""
    tts = ElevenLabsTTS()
    
    # List voices
    voices = await tts.get_voices()
    print(f"📢 Available voices: {len(voices)}")
    for v in voices[:5]:
        print(f"  - {v['name']} ({v['voice_id']})")
    
    # Test synthesis
    print("\n🎙️ Testing synthesis...")
    audio = await tts.synthesize("Hola, soy Nix. ¿En qué puedo ayudarte hoy?")
    if audio:
        print(f"✅ Generated {len(audio)} bytes of audio")
        
        # Save test file
        with open('/tmp/nix_test.raw', 'wb') as f:
            f.write(audio)
        print("💾 Saved to /tmp/nix_test.raw")

if __name__ == "__main__":
    asyncio.run(test_tts())
