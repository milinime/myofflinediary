#!/usr/bin/env python3
"""
Script de travailleur IA externe.
Ce script tourne en tant que processus séparé et gère les modèles GGUF.
Communication via JSON sur stdin/stdout.
"""

import sys
import json
import os
import threading
import time
from pathlib import Path

# --- Import llama-cpp-python pour IA ---
try:
    from llama_cpp import Llama
    LLAMA_CPP_AVAILABLE = True
except ImportError:
    LLAMA_CPP_AVAILABLE = False
    print("Module llama-cpp-python non installé. Installez-le avec: pip install llama-cpp-python", file=sys.stderr)
    sys.exit(1)

class IAWorker:
    """Gère les opérations IA dans un processus séparé."""

    GENERATION_KEYS = frozenset({
        'max_tokens', 'temperature', 'top_p', 'top_k', 'repeat_penalty',
        'presence_penalty', 'frequency_penalty', 'stop', 'stream',
    })
    
    def __init__(self):
        self.llama_model = None
        self.llama_model_path = None
        self.model_lock = threading.Lock()
        self.running = True
        self.tokens_generated = 0
        self.generation_start_time = None

    @staticmethod
    def _sanitize_model_config(config):
        """Ne conserve que les options valides pour Llama()."""
        cfg = config or {}
        chat_format = str(cfg.get('chat_format', '') or '').strip().lower()
        if chat_format in {'auto', 'default', ''}:
            chat_format = None

        model_kwargs = {
            'n_ctx': max(512, int(cfg.get('n_ctx', 4096))),
            'n_threads': max(1, int(cfg.get('n_threads', 4))),
            'n_gpu_layers': int(cfg.get('n_gpu_layers', 0)),
            'verbose': False,
        }
        if chat_format:
            model_kwargs['chat_format'] = chat_format
        return model_kwargs

    @staticmethod
    def _sanitize_generation_kwargs(generation_kwargs):
        """Retire n_ctx et autres clés de chargement passées par erreur."""
        raw = generation_kwargs or {}
        cleaned = {
            'max_tokens': max(16, int(raw.get('max_tokens', 512))),
            'temperature': float(raw.get('temperature', 0.7)),
            'top_p': float(raw.get('top_p', 0.95)),
            'top_k': int(raw.get('top_k', 40)),
            'repeat_penalty': float(raw.get('repeat_penalty', 1.1)),
        }
        for key in IAWorker.GENERATION_KEYS:
            if key in raw and key not in cleaned:
                cleaned[key] = raw[key]
        return cleaned
        
    def load_model(self, model_path, config):
        """Charge un modèle GGUF."""
        try:
            if not os.path.exists(model_path):
                return False, f"Fichier modèle introuvable: {model_path}"
            
            with self.model_lock:
                if self.llama_model is not None:
                    del self.llama_model
                    self.llama_model = None
                
                model_kwargs = self._sanitize_model_config(config)
                model_kwargs['model_path'] = model_path
                
                model_name_lower = os.path.basename(model_path).lower()
                if 'qwen' in model_name_lower and '3.5' in model_name_lower:
                    model_kwargs['thinking'] = {
                        'type': 'disabled',
                        'budget_tokens': 0,
                    }
                
                try:
                    self.llama_model = Llama(**model_kwargs)
                except TypeError as type_error:
                    if 'thinking' in model_kwargs:
                        model_kwargs.pop('thinking', None)
                        self.llama_model = Llama(**model_kwargs)
                    else:
                        raise type_error

                self.llama_model_path = model_path
                self.tokens_generated = 0
                
            return True, f"Modèle chargé: {os.path.basename(model_path)}"
            
        except MemoryError as e:
            return False, f"Mémoire insuffisante: {e}"
        except Exception as e:
            return False, f"Erreur chargement modèle: {e}"
    
    def unload_model(self):
        """Décharge le modèle IA."""
        try:
            with self.model_lock:
                if self.llama_model is not None:
                    del self.llama_model
                    self.llama_model = None
                    self.llama_model_path = None
            return True, "Modèle déchargé"
        except Exception as e:
            return False, f"Erreur déchargement: {e}"
    
    def _apply_attachments_to_messages(self, messages, attachments):
        """Ajoute le contexte photo/vision au dernier message utilisateur."""
        if not attachments or not messages:
            return messages

        messages = [dict(item) for item in messages]
        photo_path = attachments.get('photo_path')
        vision_model_path = attachments.get('vision_model_path')
        if not photo_path:
            return messages

        note_parts = [f"[Photo jointe: {photo_path}]"]
        if vision_model_path:
            note_parts.append(f"[Modèle vision: {os.path.basename(vision_model_path)}]")
        if not os.path.exists(photo_path):
            note_parts.append("[Attention: fichier photo introuvable sur le disque]")

        for index in range(len(messages) - 1, -1, -1):
            if messages[index].get('role') == 'user':
                prefix = "\n".join(note_parts)
                messages[index]['content'] = f"{messages[index].get('content', '')}\n\n{prefix}".strip()
                break
        return messages

    def generate_response(self, messages, generation_kwargs, attachments=None):
        """Génère une réponse IA."""
        try:
            with self.model_lock:
                if self.llama_model is None:
                    return False, None, "Le modèle n'est pas chargé"

                messages = self._apply_attachments_to_messages(messages, attachments)
                safe_kwargs = self._sanitize_generation_kwargs(generation_kwargs)
                
                self.tokens_generated = 0
                self.generation_start_time = time.time()
                
                response = self.llama_model.create_chat_completion(
                    messages=messages,
                    **safe_kwargs
                )
            
            # Extraire le texte généré
            if response and 'choices' in response and len(response['choices']) > 0:
                text = response['choices'][0]['message']['content']
                usage = response.get('usage', {})
                self.tokens_generated = usage.get('completion_tokens', 0)
                return True, text, None
            else:
                return False, None, "Réponse vide du modèle"
                
        except Exception as e:
            return False, None, f"Erreur génération: {e}"
    
    def handle_command(self, command):
        """Traite une commande reçue via JSON."""
        try:
            action = command.get('action')
            
            if action == 'load_model':
                model_path = command.get('model_path')
                config = command.get('config', {})
                success, message = self.load_model(model_path, config)
                return {
                    'status': 'ok' if success else 'error',
                    'message': message
                }
            
            elif action == 'unload_model':
                success, message = self.unload_model()
                return {
                    'status': 'ok' if success else 'error',
                    'message': message
                }
            
            elif action == 'generate':
                messages = command.get('messages', [])
                generation_kwargs = command.get('generation_kwargs', {})
                attachments = command.get('attachments')
                success, text, error = self.generate_response(messages, generation_kwargs, attachments=attachments)
                if success:
                    return {
                        'status': 'ok',
                        'text': text,
                        'tokens_generated': self.tokens_generated
                    }
                else:
                    return {
                        'status': 'error',
                        'message': error
                    }
            
            elif action == 'status':
                with self.model_lock:
                    return {
                        'status': 'ok',
                        'model_loaded': self.llama_model is not None,
                        'model_path': self.llama_model_path,
                        'tokens_generated': self.tokens_generated
                    }
            
            elif action == 'quit':
                self.running = False
                return {
                    'status': 'ok',
                    'message': 'Arrêt du travailleur IA'
                }
            
            else:
                return {
                    'status': 'error',
                    'message': f'Action inconnue: {action}'
                }
        
        except Exception as e:
            return {
                'status': 'error',
                'message': f'Erreur traitement commande: {e}'
            }
    
    def run(self):
        """Boucle principale pour lire les commandes JSON depuis stdin."""
        try:
            while self.running:
                try:
                    # Lire une ligne JSON depuis stdin
                    line = sys.stdin.readline()
                    if not line:
                        break
                    
                    # Traiter la commande
                    command = json.loads(line.strip())
                    response = self.handle_command(command)
                    
                    # Envoyer la réponse via stdout
                    print(json.dumps(response, ensure_ascii=False))
                    sys.stdout.flush()
                    
                except json.JSONDecodeError as e:
                    error_response = {
                        'status': 'error',
                        'message': f'JSON mal formé: {e}'
                    }
                    print(json.dumps(error_response))
                    sys.stdout.flush()
                
                except Exception as e:
                    error_response = {
                        'status': 'error',
                        'message': f'Erreur: {e}'
                    }
                    print(json.dumps(error_response))
                    sys.stdout.flush()
        
        finally:
            # Nettoyer avant de quitter
            self.unload_model()


if __name__ == '__main__':
    worker = IAWorker()
    worker.run()
