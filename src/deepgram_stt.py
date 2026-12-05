"""
Deepgram Speech-to-Text Module
Handles real-time audio transcription with streaming support
"""
import asyncio
import json
from typing import Callable, Optional
from deepgram import Deepgram
import websockets

import sys
sys.path.append('..')
from config.settings import settings


class DeepgramSTT:
    """Real-time Speech-to-Text using Deepgram"""
    
    def __init__(self, on_transcript: Callable[[str, bool], None]):
        """
        Initialize Deepgram STT
        
        Args:
            on_transcript: Callback function(text, is_final) called when transcript is ready
        """
        self.api_key = settings.DEEPGRAM_API_KEY
        self.on_transcript = on_transcript
        self.ws: Optional[websockets.WebSocketClientProtocol] = None
        self.is_connected = False
        
    async def connect(self):
        """Establish WebSocket connection to Deepgram"""
        url = (
            f"wss://api.deepgram.com/v1/listen?"
            f"encoding=mulaw"
            f"&sample_rate={settings.SAMPLE_RATE}"
            f"&channels={settings.CHANNELS}"
            f"&language={settings.STT_LANGUAGE}"
            f"&model={settings.STT_MODEL}"
            f"&punctuate=true"
            f"&interim_results=true"
            f"&endpointing=300"
        )
        
        headers = {"Authorization": f"Token {self.api_key}"}
        
        try:
            self.ws = await websockets.connect(url, extra_headers=headers)
            self.is_connected = True
            print("✅ Deepgram STT connected")
            
            # Start listening for responses
            asyncio.create_task(self._listen_responses())
            
        except Exception as e:
            print(f"❌ Deepgram connection error: {e}")
            self.is_connected = False
            
    async def _listen_responses(self):
        """Listen for transcription responses from Deepgram"""
        try:
            async for message in self.ws:
                data = json.loads(message)
                
                if 'channel' in data:
                    transcript = data['channel']['alternatives'][0]['transcript']
                    is_final = data.get('is_final', False)
                    
                    if transcript.strip():
                        await self.on_transcript(transcript, is_final)
                        
        except websockets.exceptions.ConnectionClosed:
            print("🔌 Deepgram connection closed")
            self.is_connected = False
        except Exception as e:
            print(f"❌ Deepgram listen error: {e}")
            
    async def send_audio(self, audio_data: bytes):
        """Send audio chunk to Deepgram for transcription"""
        if self.ws and self.is_connected:
            try:
                await self.ws.send(audio_data)
            except Exception as e:
                print(f"❌ Error sending audio: {e}")
                
    async def close(self):
        """Close the Deepgram connection"""
        if self.ws:
            await self.ws.close()
            self.is_connected = False
            print("🔌 Deepgram STT disconnected")


# Standalone test
async def test_deepgram():
    """Test Deepgram connection"""
    async def on_transcript(text, is_final):
        status = "✅ FINAL" if is_final else "⏳ interim"
        print(f"{status}: {text}")
    
    stt = DeepgramSTT(on_transcript)
    await stt.connect()
    
    # Keep alive for testing
    await asyncio.sleep(30)
    await stt.close()

if __name__ == "__main__":
    asyncio.run(test_deepgram())
