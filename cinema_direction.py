"""Serializable V2 direction. The Studio validates and compiles the output again."""
import math
from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator

class StrictDirection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)

ID = Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{1,23}$")]
Color = Annotated[str, Field(pattern=r"^#[0-9a-fA-F]{6}$")]
Mark = Annotated[float, Field(ge=-18,le=18)]
Point = Annotated[list[Mark],Field(min_length=3,max_length=3)]
Unit = Annotated[float,Field(ge=0,le=1)]
Interval = Annotated[list[Unit],Field(min_length=2,max_length=2)]
Voice = Literal["pf_dora","pm_alex","pm_santa"]
Light = Literal["work","emergency","blackout","signal"]
Stage = Literal["street","tunnel","archive","bridge","dock","chamber","room","hall","forest-path",
                "desert-ruins","lunar-ridge","lab-workbench","reef-dock","relay-yard","relay-control"]
PropID = Literal["beacon","radio","gate","button","network","buoy","hatch","beam","handhold",
                 "phone","roomdoor","table","fuse","fusebox"]
Sound = Literal["ring","steps","slam","ping","knock","answer","current","gate","click","wake",
                "splash","latch","breath","trip","spark","relay","wind"]

class Actor(StrictDirection):
    id: ID
    name: str = Field(min_length=1,max_length=28)
    profile: Literal["operator","keeper","courier"]
    suit: Color
    skin: Color
    hair: Color
    hairStyle: Literal["short","crest","bob","bun","curly"]
    voiceId: Voice

class Grip(StrictDirection):
    prop: PropID
    shape: Literal["grip","finger","fist"]
    during: Interval | None = None

class Performance(StrictDirection):
    id: ID
    pose: Literal["swim","brace","kneel","reach","stand","float","pull","walk","run","listen"]
    mood: Literal["calm","worry","focus","surprise","relief","fear"]
    at: Point | None = None
    to: Point | None = None
    yaw: float | None = Field(default=None,ge=-math.pi,le=math.pi)
    look: ID | None = None
    gesture: Literal["wave","point","talk","flinch"] | None = None
    left: Grip | None = None
    right: Grip | None = None

class Prop(StrictDirection):
    id: PropID
    at: Point
    to: Point | None = None
    display: Literal["incoming","self","connected","sister","off"] | None = None

class CueSound(StrictDirection):
    at: Unit
    sound: Sound

class Camera(StrictDirection):
    format: Literal["wide","medium","close","detail"]
    subject: ID
    side: float = Field(default=0.0,ge=-1,le=1)
    push: float = Field(default=0.0,ge=-.35,le=.35)
    ensemble: bool = False

class VoiceDirection(StrictDirection):
    delivery: Literal["neutral","suspense","curiosity","urgent","fear","surprise","serene","emphasis"] = "neutral"
    pace: float | None = Field(default=None,ge=.82,le=1.10)
    pauseMs: int | None = Field(default=None,ge=0,le=900)
    spoken: str | None = Field(default=None,min_length=1,max_length=210,pattern=r"^[\p{L}\p{M}\d .,!?:;'\x22’…—–-]+$")

class Shot(StrictDirection):
    intent: str = Field(min_length=3,max_length=145,pattern=r"^[^\r\n]+$")
    line: str = Field(max_length=175,pattern=r"^[^\r\n]*$")
    silence: float | None = Field(default=None,ge=.35,le=4)
    light: Light
    lightTo: Light | None = None
    lightAt: float | None = Field(default=None,gt=0,lt=.92)
    speaker: ID = "narrator"
    voice: Literal["direct","radio"] = "direct"
    voiceDirection: VoiceDirection | None = None
    actors: list[Performance] = Field(max_length=4)
    props: list[Prop] = Field(default_factory=list,max_length=8)
    camera: Camera
    sounds: list[CueSound] = Field(default_factory=list,max_length=8)
    gate: Interval | None = None

class Scene(StrictDirection):
    label: str = Field(min_length=1,max_length=45,pattern=r"^[^\r\n]+$")
    stage: Stage
    shots: list[Shot] = Field(min_length=1,max_length=5)

class DirectionBoard(StrictDirection):
    version: Literal[2]
    kind: Literal["fiction"]
    title: str = Field(min_length=3,max_length=90,pattern=r"^[^\r\n]+$")
    world: Literal["ocean","space","forest","desert","city","lab"] = "city"
    genre: Literal["suspense","adventure","drama"]
    duration: int = Field(ge=15,le=90)
    timing: Literal["audio"] = "audio"
    narratorVoice: Voice
    cast: list[Actor] = Field(min_length=1,max_length=4)
    scenes: list[Scene] = Field(min_length=2,max_length=5)

    @model_validator(mode="after")
    def references(self):
        roster={actor.id for actor in self.cast}
        if len(roster)!=len(self.cast) or "narrator" in roster or not self.title.strip():
            raise ValueError("cast")
        for scene in self.scenes:
            previous=set()
            if not scene.label.strip():
                raise ValueError("scene")
            for shot in scene.shots:
                present={actor.id for actor in shot.actors}
                props={prop.id for prop in shot.props}
                if len(present)!=len(shot.actors) or not present<=roster or len(props)!=len(shot.props) or props & roster:
                    raise ValueError("identities")
                subjects=props if shot.camera.format=="detail" else present
                if shot.camera.subject not in subjects:
                    raise ValueError("camera")
                if shot.voice=="radio":
                    if shot.speaker not in roster or "radio" not in props:
                        raise ValueError("radio")
                elif shot.speaker!="narrator" and shot.speaker not in present:
                    raise ValueError("speaker")
                if shot.silence is not None:
                    if shot.line or shot.speaker!="narrator" or shot.voice!="direct":
                        raise ValueError("silence")
                elif not shot.line.strip() or any(len(w)>34 for w in shot.line.split()):
                    raise ValueError("spoken line")
                if (shot.lightTo is None)!=(shot.lightAt is None):
                    raise ValueError("lighting transition")
                if any(prop.display is not None and prop.id!="phone" for prop in shot.props):
                    raise ValueError("display")
                for actor in shot.actors:
                    if actor.at is None and actor.id not in previous:
                        raise ValueError("actor continuity")
                    if actor.look is not None and (actor.look==actor.id or actor.look not in present|props):
                        raise ValueError("look target")
                    for contact in (actor.left,actor.right):
                        if contact and (contact.prop not in props or contact.during and contact.during[0]>=contact.during[1]):
                            raise ValueError("grip")
                previous=present
        return self
