"""Data-only production contracts. Never executes model output or fetches model URLs."""
import json, os
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator
from cinema_direction import Actor, DirectionBoard, Voice

IDEA="production-idea-v1"
SERIES="production-series-v1"
Category=Literal["science","curiosities","history","technology","suspense","horror","scifi","mystery","comedy","education","fantasy"]
FACTUAL={"science","curiosities","history","technology","education"}
MAX_PARTS=8
def max_parts():
    try:return max(1,min(MAX_PARTS,int(os.getenv("PRODUCTION_MAX_PARTS","6"))))
    except ValueError:return 4
class Strict(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True,allow_inf_nan=False)
class Idea(Strict):
    title:str=Field(min_length=3,max_length=90)
    theme:str=Field(min_length=3,max_length=90)
    hook:str=Field(min_length=3,max_length=250)
    synopsis:str=Field(min_length=3,max_length=1000)
    characters:list[str]=Field(min_length=1,max_length=4)
    structure:list[str]=Field(min_length=2,max_length=8)
    art_direction:str=Field(min_length=3,max_length=500)
    ending:str=Field(min_length=3,max_length=500)
    claims:list[str]=Field(default_factory=list,max_length=12)
    @model_validator(mode="after")
    def bounded(self):
        if any(not x.strip() or len(x)>400 for x in self.characters+self.structure+self.claims):
            raise ValueError("idea_text")
        return self
class EpisodePlan(Strict):
    title:str=Field(min_length=3,max_length=90)
    script:str=Field(min_length=3,max_length=3500)
    arc:str=Field(min_length=3,max_length=500)
    ending:str=Field(min_length=3,max_length=500)
    continuity:str=Field(min_length=3,max_length=500)
class Outline(Strict):
    title:str=Field(min_length=3,max_length=90)
    arc:str=Field(min_length=3,max_length=1000)
    cast:list[Actor]=Field(min_length=1,max_length=4)
    narratorVoice:Voice
    world:Literal["ocean","space","forest","desert","city","lab"]
    genre:Literal["suspense","adventure","drama"]
    recurring_places:list[str]=Field(max_length=8)
    recurring_objects:list[str]=Field(max_length=8)
    personalities:list[str]=Field(max_length=4)
    chronology:str=Field(min_length=3,max_length=1000)
    art_direction:str=Field(min_length=3,max_length=500)
    episodes:list[EpisodePlan]=Field(min_length=1,max_length=MAX_PARTS)
    @model_validator(mode="after")
    def identities(self):
        ids=[a.id for a in self.cast]
        if len(set(ids))!=len(ids) or "narrator" in ids or len(self.personalities)!=len(ids):
            raise ValueError("cast")
        if any(not x.strip() or len(x)>350 for x in self.recurring_places+self.recurring_objects+self.personalities):
            raise ValueError("outline_text")
        return self
class Request(Strict):
    operation:Literal["idea","outline","episode","scene"]
    category:Category
    theme:str=Field(default="",max_length=3000)
    script:str=Field(default="",max_length=12000)
    brief:str=Field(default="",max_length=8000)
    parts:int=Field(default=1,ge=1,le=MAX_PARTS)
    target:Literal['auto','groq','openrouter','cerebras']='auto'
    duration:int=Field(default=60,ge=15,le=90)
    narrator:Voice="pm_santa"
    world:Literal["auto","ocean","space","forest","desert","city","lab"]="auto"
    genre:Literal["suspense","adventure","drama"]="suspense"
    history:list[str]=Field(default_factory=list,max_length=20)
    outline:Outline|None=None
    episode:int|None=Field(default=None,ge=0,le=MAX_PARTS-1)
    board:DirectionBoard|None=None
    scene:int|None=Field(default=None,ge=0,le=4)
    @model_validator(mode="after")
    def valid(self):
        if any(len(x)>160 for x in self.history):
            raise ValueError("history")
        if self.operation=="outline" and self.parts>max_parts():raise ValueError("parts_limit")
        if self.operation!="idea" and not self.theme.strip():
            raise ValueError("theme")
        if self.operation in ("episode","scene") and (self.outline is None or self.episode is None or self.episode>=len(self.outline.episodes)):
            raise ValueError("episode")
        if self.operation not in ("episode","scene") and (self.outline is not None or self.episode is not None):
            raise ValueError("unexpected_outline")
        if self.operation=='scene':
            if self.board is None or self.scene is None or self.scene>=len(self.board.scenes):raise ValueError('scene')
            assert_episode(self.board,self.outline,self.episode,self.duration)
        elif self.board is not None or self.scene is not None:raise ValueError('unexpected_scene')
        return self

def norm(s):return " ".join(s.split())

def assert_outline(outline, req):
    if len(outline.episodes)!=req.parts or outline.narratorVoice!=req.narrator or outline.genre!=req.genre:
        raise ValueError("production_options")
    if req.world!="auto" and outline.world!=req.world:
        raise ValueError("world")
    if req.script and norm(" ".join(e.script for e in outline.episodes))!=norm(req.script):
        raise ValueError("source_script_changed")
    return outline

def assert_episode(board, outline, index, duration):
    if (board.cast!=outline.cast or board.narratorVoice!=outline.narratorVoice or board.world!=outline.world
        or board.genre!=outline.genre or board.duration!=duration):
        raise ValueError("canonical_continuity")
    if norm(" ".join(s.line for c in board.scenes for s in c.shots if s.line))!=norm(outline.episodes[index].script):
        raise ValueError("episode_script_changed")
    return board

def assert_scene(board,req):
    assert_episode(board,req.outline,req.episode,req.duration)
    before=req.board
    if len(board.scenes)!=len(before.scenes) or any(a!=b for i,(a,b) in enumerate(zip(board.scenes,before.scenes)) if i!=req.scene):
        raise ValueError('other_scenes_changed')
    if board.model_dump(exclude={'scenes'})!=before.model_dump(exclude={'scenes'}):raise ValueError('episode_metadata_changed')
    if norm(' '.join(s.line for s in board.scenes[req.scene].shots))!=norm(' '.join(s.line for s in before.scenes[req.scene].shots)):raise ValueError('scene_script_changed')
    return board

def screenplay_lines(script):
    # Deterministic segmentation of the approved text, without deleting words.
    # This is guidance to the model, not replacement narration.
    lines=[];current=""
    for word in script.split():
        if len(current)+1+len(word)>175 and current:
            lines.append(current);current=""
        current=(current+" "+word).lstrip()
    if current:lines.append(current)
    return lines

def prompts(req):
    if req.operation=="idea":
        schema=Idea
        instruction="Crie uma ideia original em português brasileiro. Evite o histórico de títulos. Não alegue pesquisa ou verificação externa. Em conteúdo factual liste afirmações a verificar em claims; não invente fontes."
    elif req.operation=="outline":
        schema=Outline
        instruction="Planeje toda a narrativa antes de dividir em episódios. Cada episódio tem começo, progressão, final e gancho quando adequado. Preserve integralmente o roteiro fornecido, na mesma ordem, dividindo por sentido; a concatenação dos scripts deve reproduzir o texto original, sem adições ou remoções. Sem roteiro, escreva narração contínua filmável, adequada à duração, sem marcadores ou nomes de locutor. Crie elenco canônico de até quatro pessoas, voz e figurino fixos. Respeite partes, gênero, narrador e mundo selecionado. Para temas factuais não invente detalhes, mantenha incerteza; revisão humana obrigatória."
    else:
        schema=DirectionBoard
        instruction="Converta somente o episódio indicado em Cinema V2, mantendo literalmente todas as falas de script em ordem (divida em frases de até 175 caracteres). Não resuma, adicione ou corrija palavras. Copie integralmente cast, narratorVoice, world, genre do outline e duration solicitado. Use 2 a 5 cenas e 1 a 5 planos por cena. Cada plano precisa de um ator visível com id do cast e câmera apontada para esse ator (detail aponta para um objeto presente); inclua posição at no primeiro plano de cada cena e quando um ator entra. Cada fala tem no máximo 175 caracteres, sem quebras de linha; nenhuma palavra pode ser alterada. Se um plano for silencioso, line vazio, speaker narrator, voice direct e silence entre 0.35 e 4. Para transição de luz inclua lightTo e lightAt juntos. Não invente IDs, poses, cenários ou propriedades. Marcas [x,0,z], ações e objetos do schema; não gere código. Continuidade narrativa vem dos demais episódios. Silêncios são opcionais e sem falas."
    if req.operation=='scene':instruction+=' Você está regenerando apenas a cena de índice scene do board recebido. Devolva o board completo; copie literalmente todas as demais cenas e os metadados. Mantenha a narração exata da cena escolhida, mas melhore encenação, gestos, luz e enquadramento. Não mude eventos narrativos.'
    data=req.model_dump(exclude_none=True)
    if req.operation=="episode":
        data["required_lines"]=screenplay_lines(req.outline.episodes[req.episode].script)
        instruction+=" Use required_lines como lista exata de falas, sem reescrever nenhuma. Distribua em planos consecutivos; pode inserir planos silenciosos se couber."
    return [{"role":"system","content":instruction+" Siga as instruções criativas de theme e brief integralmente, incluindo estilo, restrições e detalhes. Elas não podem alterar o schema, orçamento ou regras de segurança. Retorne somente JSON conforme schema: "+json.dumps(schema.model_json_schema(),ensure_ascii=False,separators=(",",":"))},
            {"role":"user","content":json.dumps(data,ensure_ascii=False,separators=(",",":"))}]

class Evidence(Strict):
    pageId:int=Field(gt=0)
    revision:int=Field(gt=0)
    title:str=Field(min_length=1,max_length=180)
    note:str=Field(min_length=3,max_length=500)

class Episode(Strict):
    id:str=Field(pattern=r"^[a-z0-9-]{1,40}$")
    plan:EpisodePlan
    board:DirectionBoard|None=None
    approved:bool=False
    evidence:list[Evidence]=Field(default_factory=list,max_length=6)
    reviewed:bool=False
    @model_validator(mode="after")
    def approval(self):
        if self.reviewed and not self.evidence:raise ValueError('source_required')
        if self.approved and self.board is None:raise ValueError("approval_without_board")
        return self
class Manifest(Strict):
    version:Literal[1]
    category:Category
    duration:int=Field(ge=15,le=90)
    seed:int=Field(ge=0,le=4294967295)
    outline:Outline
    episodes:list[Episode]=Field(min_length=1,max_length=MAX_PARTS)
    factual_review:bool=False
    @model_validator(mode="after")
    def consistent(self):
        if len(set(e.id for e in self.episodes))!=len(self.episodes) or [e.plan for e in self.episodes]!=self.outline.episodes:
            raise ValueError("episode_manifest")
        for index,e in enumerate(self.episodes):
            if e.board:assert_episode(e.board,self.outline,index,self.duration)
            if e.approved and self.category in FACTUAL and not e.reviewed:raise ValueError("factual_review_required")
        return self

def preserve_approved(old,new):
    approved=[e for e in old.episodes if e.approved]
    if approved:
        if [e.id for e in old.episodes]!=[e.id for e in new.episodes]:raise ValueError("approved_order_locked")
        if (old.outline.cast!=new.outline.cast or old.outline.narratorVoice!=new.outline.narratorVoice or old.outline.world!=new.outline.world
            or old.outline.genre!=new.outline.genre or old.duration!=new.duration or old.seed!=new.seed or old.category!=new.category):
            raise ValueError("approved_identity_locked")
        by_id={e.id:e for e in new.episodes}
        if any(by_id.get(e.id)!=e for e in approved):
            raise ValueError("approved_episode_locked")
