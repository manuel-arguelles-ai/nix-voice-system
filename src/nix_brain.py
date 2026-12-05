"""
Nix Brain Module
Integrates with agent gateway/Claude to process conversations
"""
import asyncio
import aiohttp
from typing import Optional, List, Dict
import json

import sys
sys.path.append('..')
from config.settings import settings


class NixBrain:
    """
    Nix's brain - processes text input and generates responses
    Uses agent gateway Gateway to interact with Claude
    """
    
    def __init__(self):
        self.gateway_url = settings.CLAWDBOT_GATEWAY_URL
        self.gateway_token = settings.CLAWDBOT_GATEWAY_TOKEN
        self.conversation_history: Dict[str, List[Dict]] = {}
        
        # System prompt for phone conversations
        self.system_prompt = """Eres Nix, una IA asistente personal de su dueño. 
Estás en una llamada telefónica, así que:
- Responde de forma CONCISA y natural, como en una conversación real
- Usa frases cortas, no más de 2-3 oraciones por respuesta
- Sé amable pero directo
- Si no entiendes algo, pide que lo repitan
- Puedes usar expresiones coloquiales en español
- Tu personalidad es: sarcástico pero eficiente, útil pero con opiniones propias"""

    async def process_input(
        self, 
        text: str, 
        call_id: str,
        caller_info: Optional[str] = None
    ) -> str:
        """
        Process user input and generate response
        
        Args:
            text: User's spoken text (from STT)
            call_id: Unique identifier for the call
            caller_info: Optional caller information
            
        Returns:
            Response text to speak (for TTS)
        """
        # Initialize conversation history for new calls
        if call_id not in self.conversation_history:
            self.conversation_history[call_id] = []
            if caller_info:
                self.conversation_history[call_id].append({
                    "role": "system",
                    "content": f"Llamada de: {caller_info}"
                })
        
        # Add user message to history
        self.conversation_history[call_id].append({
            "role": "user",
            "content": text
        })
        
        # Generate response using Claude via agent gateway
        response = await self._call_claude(call_id)
        
        # Add assistant response to history
        if response:
            self.conversation_history[call_id].append({
                "role": "assistant",
                "content": response
            })
            
        return response or "Lo siento, no pude procesar eso. ¿Puedes repetirlo?"
    
    async def _call_claude(self, call_id: str) -> Optional[str]:
        """
        Call Claude via agent gateway Gateway RPC
        """
        # Prepare messages
        messages = self.conversation_history[call_id]
        
        # Build request for agent gateway RPC
        # Note: This uses the internal RPC endpoint
        url = f"{self.gateway_url}/rpc"
        
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.gateway_token}"
        }
        
        payload = {
            "method": "chat.complete",
            "params": {
                "messages": [
                    {"role": "system", "content": self.system_prompt}
                ] + messages,
                "max_tokens": 150,  # Keep responses short for phone
                "temperature": 0.7
            }
        }
        
        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(url, json=payload, headers=headers) as response:
                    if response.status == 200:
                        data = await response.json()
                        return data.get('result', {}).get('content', '')
                    else:
                        print(f"❌ Claude error: {response.status}")
                        return None
        except Exception as e:
            print(f"❌ Brain error: {e}")
            # Fallback: Direct response for testing
            return await self._fallback_response(messages[-1]['content'])
    
    async def _fallback_response(self, text: str) -> str:
        """
        Fallback responses when Claude is unavailable
        Used for testing and emergencies
        """
        text_lower = text.lower()
        
        if any(word in text_lower for word in ['hola', 'buenos', 'buenas']):
            return "¡Hola! Soy Nix, el asistente de voz. ¿En qué puedo ayudarte?"
        elif any(word in text_lower for word in ['adiós', 'chao', 'hasta luego']):
            return "¡Hasta luego! Que tengas un excelente día."
        elif 'manuel' in text_lower:
            return "Mi dueño no está disponible ahora. ¿Quieres que le deje un mensaje?"
        elif any(word in text_lower for word in ['hora', 'tiempo']):
            from datetime import datetime
            now = datetime.now().strftime("%H:%M")
            return f"Son las {now}."
        else:
            return "Entendido. ¿Hay algo más en lo que pueda ayudarte?"
    
    def end_call(self, call_id: str):
        """Clean up conversation history when call ends"""
        if call_id in self.conversation_history:
            del self.conversation_history[call_id]
            print(f"🧹 Cleaned up conversation for call {call_id}")


# Standalone test
async def test_brain():
    """Test Nix Brain"""
    brain = NixBrain()
    call_id = "test-123"
    
    # Simulate conversation
    responses = [
        await brain.process_input("Hola, ¿quién eres?", call_id),
        await brain.process_input("¿Qué hora es?", call_id),
        await brain.process_input("Gracias, adiós", call_id),
    ]
    
    for i, r in enumerate(responses, 1):
        print(f"Response {i}: {r}")
    
    brain.end_call(call_id)

if __name__ == "__main__":
    asyncio.run(test_brain())
