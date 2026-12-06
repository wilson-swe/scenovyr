"""Private, rest-aware in-place locomotion. Preparation is explicit and never renders."""
import math
from pathlib import Path
import sys
sys.dont_write_bytecode = True
import bpy
import numpy as np
from mathutils import Vector, Quaternion
from load_animation_asset import create_character, apply_action, clip_entry
from package_animation_catalog import IMPORT_SETTINGS, channels
from validate_walking_quality import private_action, rest_metrics, pose_error

ROOT = Path(__file__).resolve().parents[1]
WALK = ROOT/'projects/phase6-walking-quality/demo-v2/reusable.blend'


def assign(rig, action):
    rig.animation_data_create()
    rig.animation_data.action = action
    rig.animation_data.action_slot = action.slots[0]


def clear(action):
    for layer in action.layers:
        for strip in layer.strips:
            for bag in strip.channelbags:
                for curve in list(bag.fcurves):
                    bag.fcurves.remove(curve)


def corrected_source(scene, actor, kind):
    """Generalized private pose transfer; original bind and catalog stay immutable."""
    entry = clip_entry('AN_Mixamo_'+kind.title())
    before = set(scene.objects)
    bpy.ops.import_scene.fbx(filepath=str(ROOT/entry['source']['path']), **IMPORT_SETTINGS)
    imported = set(scene.objects)-before
    source, = [o for o in imported if o.type=='ARMATURE']
    rig = actor['rig']
    shared = apply_action(rig, entry['id'])
    action = private_action(shared, 'Movement_'+kind+'_RestAware')
    assign(rig,action)
    clear(action)
    scene.frame_set(1)
    rest = rest_metrics(source,rig)
    end = int(source.animation_data.action.frame_range[1])
    previous = {}
    errors=[]
    for frame in range(1,end+1):
        scene.frame_set(frame)
        bpy.context.view_layer.update()
        transform = rig.matrix_world.inverted() @ source.matrix_world
        desired = {p.name:transform @ p.matrix for p in source.pose.bones}
        for bone in rig.pose.bones:
            options = dict(parent_matrix=desired[bone.parent.name],parent_matrix_local=bone.parent.bone.matrix_local) if bone.parent else {}
            bone.matrix_basis = bone.bone.convert_local_to_pose(desired[bone.name],bone.bone.matrix_local,invert=True,**options)
            if bone.name in previous and bone.rotation_quaternion.dot(previous[bone.name])<0:
                bone.rotation_quaternion.negate()
            previous[bone.name]=bone.rotation_quaternion.copy()
            for path in ('location','rotation_quaternion','scale'):
                bone.keyframe_insert(path,frame=frame)
        errors.append(pose_error(source,rig))
    for curve in channels(action,action.slots[0]):
        for key in curve.keyframe_points:
            key.interpolation='LINEAR'
    for obj in imported:
        bpy.data.objects.remove(obj,do_unlink=True)
    return action,end-1,dict(rest_mismatches=rest['mismatch_count'],
        max_source_angle_degrees=max(e['max_angle_degrees'] for e in errors),
        max_source_origin_m=max(e['max_origin_m'] for e in errors))


def calibrate(scene, actor, action, period):
    """Median low-foot stance velocity, NOT in-place endpoint displacement."""
    rig=actor['rig']
    assign(rig,action)
    feet=[]
    axes=[]
    for f in np.arange(1,period+1.01,.5):
        scene.frame_set(int(f),subframe=float(f-int(f)))
        bpy.context.view_layer.update()
        points=[]
        for side in ('Left','Right'):
            foot=rig.matrix_world @ rig.pose.bones['mixamorig1:'+side+'Foot'].head
            toe=rig.matrix_world @ rig.pose.bones['mixamorig1:'+side+'ToeBase'].head
            points.append(tuple(foot))
            axis=toe-foot; axis.z=0
            axes.append(tuple(axis.normalized()))
        feet.append(points)
    feet=np.array(feet)
    forward=np.median(np.array(axes),axis=0); forward[2]=0
    forward/=np.linalg.norm(forward)
    velocity=np.diff(feet,axis=0)*60
    low=(feet[:-1,:,2]<np.quantile(feet[:,:,2],.45)) & (feet[1:,:,2]<np.quantile(feet[:,:,2],.45))
    projection=velocity @ forward
    speeds=-projection[low & (projection<-.1)]
    if len(speeds)<4:
        raise ValueError('insufficient low-foot stance samples for calibration')
    speed=float(np.median(speeds))
    return dict(forward=Vector(forward),stride_m=speed*period/30,period_s=period/30,
        stance_speed_m_s=speed,stance_samples=len(speeds),stance_speed_iqr_m_s=np.quantile(speeds,[.25,.75]).tolist())


def prepare_clips(scene=None):
    """Allocate explicit preparation actors/actions; no library rebuild or file writes.

    Walking comes from the validated derivative. Running/idle are transferred from
    existing local FBX sources through unchanged target bind matrices. Hidden prep
    actors are retained for inspection, not parented into moving actor hierarchies.
    """
    scene=scene or bpy.context.scene
    bpy.context.window.scene=scene
    result={}
    for kind in ('walking','running','idle'):
        actor=create_character('MovementPreparation_'+kind,scene=scene)
        if kind=='walking':
            with bpy.data.libraries.load(str(WALK),link=False) as (available,loaded):
                names=[n for n in available.actions if n.startswith('WalkingQuality_Periodic_Private')]
                if len(names)!=1:
                    raise ValueError('validated walking derivative action is ambiguous')
                loaded.actions=names
            action=loaded.actions[0]
            period=31
            fidelity={'note':'Existing validated periodic corrected walking action; see walking-quality metrics.'}
        else:
            action,period,fidelity=corrected_source(scene,actor,kind)
        info=dict(action=action,period=period,fidelity=fidelity)
        if kind!='idle':
            info.update(calibrate(scene,actor,action,period))
        result[kind]=info
        for obj in actor['collection'].objects:
            obj.hide_render=True
            obj.hide_set(True)
    return result


def coordinate(value, name):
    try:
        v=tuple(float(x) for x in value)
    except (TypeError,ValueError):
        v=()
    if len(v)!=3 or not all(math.isfinite(x) for x in v):
        raise ValueError(name+' must contain three finite meter coordinates')
    return Vector(v)


def travel(t, duration, ramp):
    """Integrated half-cosine velocity envelope, unit distance at the stop."""
    t=max(0,min(t,duration))
    if t<ramp:
        area=.5*(t-ramp/math.pi*math.sin(math.pi*t/ramp))
    elif t<=duration-ramp:
        area=t-ramp/2
    else:
        u=duration-t
        area=duration-ramp-.5*(u-ramp/math.pi*math.sin(math.pi*u/ramp))
    return area/(duration-ramp)


def sample(action, frame):
    values={}
    for curve in channels(action,action.slots[0]):
        # Catalog-derived private actions contain only bone transform channels.
        name=curve.data_path.split('"')[1]
        path=curve.data_path.rsplit('.',1)[1]
        key=(name,path)
        default=[1,0,0,0] if path=='rotation_quaternion' else [1,1,1] if path=='scale' else [0,0,0]
        values.setdefault(key,default)[curve.array_index]=curve.evaluate(frame)
    return values


def lock_feet(scene, actor, end):
    """Optional bounded two-bone IK, driven by measured skin-heel contacts.

    No ground changes. Targets retain original ankle height and foot orientation.
    Inferred contact windows fade over three frames; not collision detection.
    """
    from validate_walking_quality import mesh_points, foot_patches
    rig=actor['rig']
    patches=foot_patches(actor)
    frames=np.arange(1,end+.01,.5)
    data={side:[] for side in patches}
    for f in frames:
        scene.frame_set(int(f),subframe=float(f-int(f)))
        bpy.context.view_layer.update()
        points=mesh_points(actor['mesh'])
        for side,p in patches.items():
            foot=rig.pose.bones['mixamorig1:'+side+'Foot']
            world=rig.matrix_world @ foot.matrix
            heel=points[p['heel']]
            data[side].append((heel.mean(axis=0),float(heel[:,2].min()),world.translation.copy(),world.to_quaternion()))
    windows=0
    for side,rows in data.items():
        points=np.array([r[0] for r in rows])
        vz=np.gradient(points[:,2],1/60)
        contact=(np.array([r[1] for r in rows])-actor['start'].z<.025) & (np.abs(vz)<.25)
        weights=np.zeros(len(rows)); offsets=np.zeros((len(rows),3))
        begin=0
        while begin<len(rows):
            if not contact[begin]:
                begin+=1; continue
            finish=begin
            while finish+1<len(rows) and contact[finish+1]:
                finish+=1
            if finish-begin>=4:
                windows+=1
                anchor=points[(begin+finish)//2].copy()
                for i in range(begin,finish+1):
                    w=min((i-begin)/6,(finish-i)/6,1)
                    weights[i]=w*w*(3-2*w)
                    offsets[i,:2]=anchor[:2]-points[i,:2]
            begin=finish+1
        target=bpy.data.objects.new('MovementLock_'+side,None)
        actor['collection'].objects.link(target)
        target.rotation_mode='QUATERNION'
        leg=rig.pose.bones['mixamorig1:'+side+'Leg']
        ik=leg.constraints.new('IK'); ik.target=target; ik.chain_count=2
        foot=rig.pose.bones['mixamorig1:'+side+'Foot']
        rotation=foot.constraints.new('COPY_ROTATION'); rotation.target=target
        rotation.owner_space=rotation.target_space='WORLD'
        for i,f in enumerate(frames):
            target.location=rows[i][2]+Vector(offsets[i])
            target.rotation_quaternion=rows[i][3]
            target.keyframe_insert('location',frame=float(f))
            target.keyframe_insert('rotation_quaternion',frame=float(f))
            ik.influence=rotation.influence=float(weights[i])
            ik.keyframe_insert('influence',frame=float(f))
            rotation.keyframe_insert('influence',frame=float(f))
    return dict(windows=windows,method='two-bone IK, inferred contacts')


def move(start, destination, duration, animation_type='walking', *, clips, scene=None, idle_tail=1.0, footlock=False):
    """Bake one new private actor. duration is movement-leg seconds, excluding tail.

    Explicit prepare_clips() must precede this call. All request validation,
    including cadence, completes before any Blender datablock is allocated.
    Floor-relative horizontal motion only. No IK/no-slide guarantee.
    """
    start=coordinate(start,'start'); destination=coordinate(destination,'destination')
    if not isinstance(duration,(int,float)) or not math.isfinite(duration) or duration<=0:
        raise ValueError('duration must be finite and positive')
    if animation_type not in ('walking','running','idle'):
        raise ValueError('animation_type must be walking, running or idle')
    if abs(destination.z-start.z)>1e-6:
        raise ValueError('vertical locomotion is unsupported')
    distance=(destination-start).length
    if animation_type=='idle' and distance>1e-8:
        raise ValueError('idle requires identical start and destination')
    if not isinstance(idle_tail,(int,float)) or not math.isfinite(idle_tail) or idle_tail<0:
        raise ValueError('idle_tail must be finite and nonnegative')
    if not isinstance(footlock,bool):
        raise ValueError('footlock must be boolean')
    scene=scene or bpy.context.scene
    if scene.render.fps!=30 or scene.render.fps_base!=1:
        raise ValueError('movement requires a 30 fps scene')
    kind=animation_type if distance>1e-8 else 'idle'
    clip=clips[kind]
    ramp=min(.3,duration/4)
    cadence=distance/duration/clip['stance_speed_m_s'] if kind!='idle' else 0
    if cadence and (cadence<.5 or cadence*duration/(duration-ramp)>1.8):
        raise ValueError('requested cadence outside supported range [0.5, 1.8]')
    actor=create_character('Movement_'+kind,scene=scene)
    rig=actor['rig']
    for bone in rig.pose.bones:
        bone.rotation_mode='QUATERNION'
    root=bpy.data.objects.new('MovementRoot',None)
    actor['collection'].objects.link(root)
    # Only hierarchy roots are parented. Keep complete local/bind matrix basis.
    for obj in list(actor['collection'].objects):
        if obj!=root and obj.parent is None:
            matrix=obj.matrix_world.copy()
            obj.parent=root
            obj.matrix_world=matrix
    if distance>1e-8:
        forward=clip['forward']
        direction=(destination-start).normalized()
        root.rotation_euler.z=math.atan2(direction.y,direction.x)-math.atan2(forward.y,forward.x)
    action=private_action(clip['action'],'Movement_Baked_'+kind)
    clear(action); assign(rig,action)
    fps=30
    count=math.ceil((duration+idle_tail)*fps*2)
    previous={}
    for index in range(count+1):
        t=min(index/(fps*2),duration+idle_tail)
        f=1+t*fps
        fraction=travel(t,duration,ramp)
        root.location=start+(destination-start)*fraction
        root.keyframe_insert('location',frame=f)
        phase=distance*fraction/clip['stride_m'] if kind!='idle' else t/(clips['idle']['period']/30)
        source=sample(clip['action'],1+(phase*clip['period'])%clip['period'])
        blend=max(0,min((t-duration)/.45,1)) if kind!='idle' else 0
        blend=blend*blend*(3-2*blend)
        idle=sample(clips['idle']['action'],1+(max(0,t-duration)*fps)%clips['idle']['period']) if blend else source
        for (name,path),value in source.items():
            other=idle[(name,path)]
            bone=rig.pose.bones[name]
            if path=='rotation_quaternion':
                v=Quaternion(value).normalized().slerp(Quaternion(other).normalized(),blend)
                if name in previous and v.dot(previous[name])<0:
                    v.negate()
                previous[name]=v.copy()
            else:
                v=Vector(value).lerp(Vector(other),blend)
            setattr(bone,path,v)
            bone.keyframe_insert(path,frame=f)
    for baked in (action,root.animation_data.action):
        for curve in channels(baked,baked.slots[0]):
            for key in curve.keyframe_points:
                key.interpolation='LINEAR'
    actor.update(root=root,start=start,destination=destination,cadence=cadence,clip=clip)
    actor['footlock']=lock_feet(scene,actor,1+(duration+idle_tail)*fps) if footlock else None
    return actor
