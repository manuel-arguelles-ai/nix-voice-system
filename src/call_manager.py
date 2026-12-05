"""
Call Manager Module
Orchestrates the voice pipeline: STT -> Brain -> TTS
"""
import asyncio
from typing import Dict, Optional
from dataclasses import dataclass, field
from datetime import datetime

from deepgram_stt import DeepgramSTT
from elevenlabs_tts import ElevenLabsTTS
from nix_brain import NixBrain
from twilio_handler import MediaStreamHandler


@dataclass
class ActiveCall:
    """Represents an active phone call"""
    call_sid: str
    caller: str
    started_at: datetime
    stt: DeepgramSTT
    tts: ElevenLabsTTS
    brain: NixBrain
    media_handler: MediaStreamHandler
    transcript_buffer: str = ""
    is_speaking: bool = False
    last_speech_time: Optional[datetime] = None


class CallManager:
    """
    Manages all active calls and coordinates the voice pipeline
    """
    
    def __init__(self):
        self.active_calls: Dict[str, ActiveCall] = {}
        self.tts = ElevenLabsTTS()  # Shared TTS instance
        self.brain = NixBrain()  # Shared brain instance
        
        # Silence detection settings
        self.silence_threshold_ms = 1000  # Consider speech complete after 1s silence
        
    async def start_call(
        self, 
        call_sid: str, 
        caller: str,
        media_handler: MediaStreamHandler
    ) -> ActiveCall:
        """
        Initialize a new call with all components
        """
        # Create STT instance with transcript callback
        stt = DeepgramSTT(
            on_transcript=lambda text, is_final: asyncio.create_task(
                self._handle_transcript(call_sid, text, is_final)
            )
        )
        
        # Connect STT
        await stt.connect()
        
        # Create call object
        call = ActiveCall(
            call_sid=call_sid,
            caller=caller,
            started_at=datetime.now(),
            stt=stt,
            tts=self.tts,
            brain=self.brain,
            media_handler=media_handler
        )
        
        self.active_calls[call_sid] = call
        print(f"📞 Call manager: Started {call_sid}")
        
        return call
    
    async def _handle_transcript(self, call_sid: str, text: str, is_final: bool):
        """
        Handle incoming transcript from STT
        """
        if call_sid not in self.active_calls:
            return
            
        call = self.active_calls[call_sid]
        
        if is_final:
            # Complete utterance received
            full_text = (call.transcript_buffer + " " + text).strip()
            call.transcript_buffer = ""
            
            if full_text:
                print(f"🎤 [{call_sid}] User said: {full_text}")
                
                # Process with brain and respond
                await self._generate_response(call_sid, full_text)
        else:
            # Interim result - buffer it
            call.transcript_buffer = text
            call.last_speech_time = datetime.now()
            
    async def _generate_response(self, call_sid: str, user_text: str):
        """
        Generate and speak response to user
        """
        if call_sid not in self.active_calls:
            return
            
        call = self.active_calls[call_sid]
        
        # Mark as speaking (prevent interruption)
        call.is_speaking = True
        
        try:
            # Get response from brain
            response_text = await call.brain.process_input(
                text=user_text,
                call_id=call_sid,
                caller_info=call.caller
            )
            
            print(f"🤖 [{call_sid}] Nix says: {response_text}")
            
            # Clear any queued audio
            await call.media_handler.send_clear()
            
            # Stream TTS audio back
            async for audio_chunk in call.tts.synthesize_stream(response_text):
                if call_sid in self.active_calls:  # Check call still active
                    await call.media_handler.send_audio(audio_chunk)
                else:
                    break
                    
        except Exception as e:
            print(f"❌ Response generation error: {e}")
        finally:
            call.is_speaking = False
            
    async def handle_audio(self, call_sid: str, audio_data: bytes):
        """
        Handle incoming audio from caller
        """
        if call_sid not in self.active_calls:
            return
            
        call = self.active_calls[call_sid]
        
        # Forward to STT
        await call.stt.send_audio(audio_data)
        
    async def end_call(self, call_sid: str):
        """
        Clean up when call ends
        """
        if call_sid not in self.active_calls:
            return
            
        call = self.active_calls[call_sid]
        
        # Close STT connection
        await call.stt.close()
        
        # Clean up brain history
        call.brain.end_call(call_sid)
        
        # Calculate duration
        duration = datetime.now() - call.started_at
        
        # Remove from active calls
        del self.active_calls[call_sid]
        
        print(f"📵 Call manager: Ended {call_sid} (duration: {duration})")
        
    def get_active_calls(self) -> list:
        """Get list of active calls"""
        return [
            {
                'call_sid': c.call_sid,
                'caller': c.caller,
                'started_at': c.started_at.isoformat(),
                'duration_seconds': (datetime.now() - c.started_at).seconds
            }
            for c in self.active_calls.values()
        ]


# Global call manager instance
call_manager = CallManager()
