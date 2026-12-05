"""
Twilio Handler Module
Manages VoIP calls, webhooks, and media streams
"""
import asyncio
import json
import base64
from typing import Optional, Callable
from fastapi import WebSocket
from twilio.rest import Client
from twilio.twiml.voice_response import VoiceResponse, Connect, Stream

import sys
sys.path.append('..')
from config.settings import settings


class TwilioHandler:
    """
    Handles Twilio VoIP integration
    - Incoming/outgoing calls
    - Media streams (bidirectional audio)
    - Call control
    """
    
    def __init__(self):
        self.client = Client(
            settings.TWILIO_ACCOUNT_SID,
            settings.TWILIO_AUTH_TOKEN
        )
        self.phone_number = settings.TWILIO_PHONE_NUMBER
        self.public_url = settings.PUBLIC_URL
        
    def generate_twiml_answer(self, stream_url: str) -> str:
        """
        Generate TwiML to answer a call and start media streaming
        
        Args:
            stream_url: WebSocket URL for media stream
            
        Returns:
            TwiML XML string
        """
        response = VoiceResponse()
        
        # Say greeting
        response.say(
            "Hola, soy Nix, el asistente de voz. ¿En qué puedo ayudarte?",
            language="es-MX",
            voice="Polly.Mia"
        )
        
        # Start bidirectional stream
        connect = Connect()
        stream = Stream(url=stream_url)
        stream.parameter(name="caller", value="{{From}}")
        connect.append(stream)
        response.append(connect)
        
        return str(response)
    
    def generate_twiml_outbound(self, stream_url: str, message: str) -> str:
        """
        Generate TwiML for outbound calls
        
        Args:
            stream_url: WebSocket URL for media stream
            message: Initial message to say
            
        Returns:
            TwiML XML string
        """
        response = VoiceResponse()
        
        # Say initial message
        response.say(message, language="es-MX", voice="Polly.Mia")
        
        # Start bidirectional stream
        connect = Connect()
        stream = Stream(url=stream_url)
        connect.append(stream)
        response.append(connect)
        
        return str(response)
    
    async def make_call(
        self, 
        to_number: str, 
        message: str = "Hola, soy Nix llamando de parte de mi dueño."
    ) -> Optional[str]:
        """
        Initiate an outbound call
        
        Args:
            to_number: Phone number to call (E.164 format)
            message: Initial message to say
            
        Returns:
            Call SID if successful, None otherwise
        """
        try:
            stream_url = f"wss://{self.public_url.replace('https://', '')}/media-stream"
            twiml = self.generate_twiml_outbound(stream_url, message)
            
            call = self.client.calls.create(
                to=to_number,
                from_=self.phone_number,
                twiml=twiml
            )
            
            print(f"📞 Call initiated: {call.sid}")
            return call.sid
            
        except Exception as e:
            print(f"❌ Call failed: {e}")
            return None
    
    async def hangup_call(self, call_sid: str):
        """End an active call"""
        try:
            self.client.calls(call_sid).update(status='completed')
            print(f"📵 Call ended: {call_sid}")
        except Exception as e:
            print(f"❌ Hangup failed: {e}")
    
    def get_active_calls(self) -> list:
        """Get list of active calls"""
        calls = self.client.calls.list(status='in-progress')
        return [
            {
                'sid': c.sid,
                'from': c.from_,
                'to': c.to,
                'duration': c.duration,
                'direction': c.direction
            }
            for c in calls
        ]


class MediaStreamHandler:
    """
    Handles bidirectional audio stream with Twilio
    Receives audio from caller, sends audio back
    """
    
    def __init__(
        self,
        on_audio_received: Callable[[bytes], None],
        on_call_start: Callable[[str, str], None],
        on_call_end: Callable[[str], None]
    ):
        """
        Args:
            on_audio_received: Callback when audio chunk received
            on_call_start: Callback when call starts (call_sid, caller)
            on_call_end: Callback when call ends (call_sid)
        """
        self.on_audio_received = on_audio_received
        self.on_call_start = on_call_start
        self.on_call_end = on_call_end
        self.stream_sid: Optional[str] = None
        self.call_sid: Optional[str] = None
        self.websocket: Optional[WebSocket] = None
        
    async def handle_websocket(self, websocket: WebSocket):
        """
        Handle incoming WebSocket connection from Twilio
        """
        await websocket.accept()
        self.websocket = websocket
        
        print("🔌 Media stream connected")
        
        try:
            async for message in websocket.iter_text():
                data = json.loads(message)
                event = data.get('event')
                
                if event == 'connected':
                    print("✅ Twilio stream connected")
                    
                elif event == 'start':
                    self.stream_sid = data['start']['streamSid']
                    self.call_sid = data['start']['callSid']
                    caller = data['start'].get('customParameters', {}).get('caller', 'Unknown')
                    print(f"📞 Call started: {self.call_sid} from {caller}")
                    await self.on_call_start(self.call_sid, caller)
                    
                elif event == 'media':
                    # Decode base64 audio
                    audio_data = base64.b64decode(data['media']['payload'])
                    await self.on_audio_received(audio_data)
                    
                elif event == 'stop':
                    print(f"📵 Call ended: {self.call_sid}")
                    await self.on_call_end(self.call_sid)
                    break
                    
        except Exception as e:
            print(f"❌ WebSocket error: {e}")
        finally:
            self.websocket = None
            
    async def send_audio(self, audio_data: bytes):
        """
        Send audio back to the caller
        
        Args:
            audio_data: Audio in mulaw format
        """
        if self.websocket and self.stream_sid:
            # Encode audio as base64
            payload = base64.b64encode(audio_data).decode('utf-8')
            
            message = {
                "event": "media",
                "streamSid": self.stream_sid,
                "media": {
                    "payload": payload
                }
            }
            
            await self.websocket.send_text(json.dumps(message))
            
    async def send_clear(self):
        """Clear the audio buffer (interrupt current playback)"""
        if self.websocket and self.stream_sid:
            message = {
                "event": "clear",
                "streamSid": self.stream_sid
            }
            await self.websocket.send_text(json.dumps(message))


# Test
def test_twiml():
    """Test TwiML generation"""
    handler = TwilioHandler()
    
    # Test answer TwiML
    twiml = handler.generate_twiml_answer("wss://example.com/stream")
    print("Answer TwiML:")
    print(twiml)
    
if __name__ == "__main__":
    test_twiml()
