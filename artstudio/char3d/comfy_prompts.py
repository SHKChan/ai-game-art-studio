"""ComfyUI API prompts for the 3D pipeline (Pixal3D INT8, tuned for a 6 GB card with --lowvram).

The two builders are the owner's ``run_comfy_multiview.py`` functions, unchanged. The studio uploads the
input images through ``/upload/image`` and rewrites the ``LoadImage`` inputs (``LOAD_NODES``), so no ComfyUI
install path is used. Reference UI workflow: ``workflows/comfyui/char3d/pixal3d_multiview_6gb.json``.

Required models (ComfyUI ``models/``): diffusion_models/pixal3d_multiview_int8_convrot.safetensors,
diffusion_models/pixal3d_int8_convrot.safetensors, clip_vision/dino_v3_L_naf_fp32.safetensors,
vae/trellis_2_shape_vae_bf16.safetensors, vae/trellis_2_texture_vae_bf16.safetensors,
geometry_estimation/moge_2_vitl_normal_fp16.safetensors (weapon only), background_removal/birefnet.safetensors.
Keep RemoveBackground -> InvertMask -> JoinImageWithAlpha and the flat "sign_mode.fill" key (V3 nodes).
"""

# LoadImage node id per input view (multi-view body) / weapon (single view).
BODY_LOAD_NODES = {"front": "10", "left": "20", "back": "30", "right": "40"}
WEAPON_LOAD_NODE = "1"
REQUIRED_MODELS = [
    ("diffusion_models", "pixal3d_multiview_int8_convrot.safetensors"),
    ("diffusion_models", "pixal3d_int8_convrot.safetensors"),
    ("clip_vision", "dino_v3_L_naf_fp32.safetensors"),
    ("vae", "trellis_2_shape_vae_bf16.safetensors"),
    ("vae", "trellis_2_texture_vae_bf16.safetensors"),
    ("geometry_estimation", "moge_2_vitl_normal_fp16.safetensors"),
    ("background_removal", "birefnet.safetensors"),
]


def build_multiview_body_prompt(
    prefix: str = "mage_mv",
    use_upsample_1024: bool = True,
    remesh_res: int = 256,
    tex_res: int = 1024,
    target_faces: int = 35000,
):
    """Build 4-view Pixal3D INT8 API prompt preserving uniform view scale across Front/Left/Back/Right."""
    p = {
        "1": {"class_type": "LoadBackgroundRemovalModel", "inputs": {"bg_removal_name": "birefnet.safetensors"}},
        "2": {"class_type": "CLIPVisionLoader", "inputs": {"clip_name": "dino_v3_L_naf_fp32.safetensors"}},
        "3": {"class_type": "UNETLoader", "inputs": {"unet_name": "pixal3d_multiview_int8_convrot.safetensors", "weight_dtype": "default"}},
        "4": {"class_type": "VAELoader", "inputs": {"vae_name": "trellis_2_shape_vae_bf16.safetensors"}},
        "5": {"class_type": "VAELoader", "inputs": {"vae_name": "trellis_2_texture_vae_bf16.safetensors"}},

        "10": {"class_type": "LoadImage", "inputs": {"image": f"{prefix}_front.png"}},
        "11": {"class_type": "RemoveBackground", "inputs": {"bg_removal_model": ["1", 0], "image": ["10", 0]}},
        "12": {"class_type": "InvertMask", "inputs": {"mask": ["11", 0]}},
        "13": {"class_type": "JoinImageWithAlpha", "inputs": {"image": ["10", 0], "alpha": ["12", 0]}},

        "20": {"class_type": "LoadImage", "inputs": {"image": f"{prefix}_left.png"}},
        "21": {"class_type": "RemoveBackground", "inputs": {"bg_removal_model": ["1", 0], "image": ["20", 0]}},
        "22": {"class_type": "InvertMask", "inputs": {"mask": ["21", 0]}},
        "23": {"class_type": "JoinImageWithAlpha", "inputs": {"image": ["20", 0], "alpha": ["22", 0]}},

        "30": {"class_type": "LoadImage", "inputs": {"image": f"{prefix}_back.png"}},
        "31": {"class_type": "RemoveBackground", "inputs": {"bg_removal_model": ["1", 0], "image": ["30", 0]}},
        "32": {"class_type": "InvertMask", "inputs": {"mask": ["31", 0]}},
        "33": {"class_type": "JoinImageWithAlpha", "inputs": {"image": ["30", 0], "alpha": ["32", 0]}},

        "40": {"class_type": "LoadImage", "inputs": {"image": f"{prefix}_right.png"}},
        "41": {"class_type": "RemoveBackground", "inputs": {"bg_removal_model": ["1", 0], "image": ["40", 0]}},
        "42": {"class_type": "InvertMask", "inputs": {"mask": ["41", 0]}},
        "43": {"class_type": "JoinImageWithAlpha", "inputs": {"image": ["40", 0], "alpha": ["42", 0]}},

        "50": {
            "class_type": "Pixal3DMultiViewConditioning",
            "inputs": {
                "clip_vision_model": ["2", 0],
                "fov": 20.0,
                "front": ["13", 0],
                "left": ["23", 0],
                "back": ["33", 0],
                "right": ["43", 0],
            },
        },

        "51": {"class_type": "CFGOverride", "inputs": {"model": ["3", 0], "cfg": 1.0, "start_percent": 0.667, "end_percent": 1.0}},
        "52": {"class_type": "RescaleCFG", "inputs": {"model": ["51", 0], "multiplier": 0.7}},
        "53": {"class_type": "ModelSamplingSD3", "inputs": {"model": ["52", 0], "shift": 5.0}},

        "54": {"class_type": "CFGOverride", "inputs": {"model": ["3", 0], "cfg": 1.0, "start_percent": 0.769, "end_percent": 1.0}},
        "55": {"class_type": "RescaleCFG", "inputs": {"model": ["54", 0], "multiplier": 0.5}},

        "60": {"class_type": "EmptyTrellis2LatentStructure", "inputs": {"batch_size": 1}},
        "61": {
            "class_type": "KSampler",
            "inputs": {
                "model": ["53", 0], "seed": 56, "steps": 12, "cfg": 7.5,
                "sampler_name": "euler", "scheduler": "normal",
                "positive": ["50", 0], "negative": ["50", 1], "latent_image": ["60", 0], "denoise": 1.0,
            },
        },
        "62": {"class_type": "VaeDecodeStructureTrellis2", "inputs": {"samples": ["61", 0], "vae": ["4", 0], "resolution": "32"}},

        "63": {"class_type": "Trellis2ShapeStage", "inputs": {"positive": ["50", 0], "negative": ["50", 1], "voxel": ["62", 0]}},
        "64": {
            "class_type": "KSampler",
            "inputs": {
                "model": ["55", 0], "seed": 42, "steps": 20, "cfg": 7.5,
                "sampler_name": "euler", "scheduler": "normal",
                "positive": ["63", 0], "negative": ["63", 1], "latent_image": ["63", 2], "denoise": 1.0,
            },
        },
    }

    if use_upsample_1024:
        p["65"] = {
            "class_type": "Trellis2UpsampleStage",
            "inputs": {"positive": ["63", 0], "negative": ["63", 1], "shape_latent": ["64", 0], "vae": ["4", 0], "target_resolution": 1024},
        }
        p["66"] = {
            "class_type": "KSampler",
            "inputs": {
                "model": ["55", 0], "seed": 42, "steps": 12, "cfg": 7.5,
                "sampler_name": "euler", "scheduler": "simple",
                "positive": ["65", 0], "negative": ["65", 1], "latent_image": ["65", 2], "denoise": 1.0,
            },
        }
        s_pos, s_neg, s_lat = ["65", 0], ["65", 1], ["66", 0]
    else:
        s_pos, s_neg, s_lat = ["63", 0], ["63", 1], ["64", 0]

    p["67"] = {"class_type": "VaeDecodeShapeTrellis", "inputs": {"samples": s_lat, "vae": ["4", 0]}}
    p["68"] = {"class_type": "Trellis2TextureStage", "inputs": {"positive": s_pos, "negative": s_neg, "shape_latent": s_lat}}
    p["69"] = {
        "class_type": "KSampler",
        "inputs": {
            "model": ["3", 0], "seed": 43, "steps": 12, "cfg": 1.0,
            "sampler_name": "euler", "scheduler": "normal",
            "positive": ["68", 0], "negative": ["68", 1], "latent_image": ["68", 2], "denoise": 1.0,
        },
    }
    p["70"] = {"class_type": "VaeDecodeTextureTrellis", "inputs": {"samples": ["69", 0], "vae": ["5", 0], "shape_subdivides": ["67", 1]}}
    p["71"] = {
        "class_type": "RemeshMesh",
        "inputs": {
            "mesh": ["67", 0], "resolution": remesh_res,
            "sign_mode": "solid", "sign_mode.fill": 20.0, "sign_mode.qef": False,
            "band": 1.0, "project_back": 0.0, "fix_poles": False, "smooth_iters": 1,
            "drop_small_components": 0.01, "precluster_max_verts": 20000000,
        },
    }
    p["72"] = {"class_type": "DecimateMesh", "inputs": {"mesh": ["71", 0], "target_face_count": target_faces, "placement_mode": "midpoint"}}
    p["73"] = {"class_type": "MeshSmoothNormals", "inputs": {"mesh": ["72", 0], "crease_angle": 180.0}}
    p["74"] = {"class_type": "UnwrapMesh", "inputs": {"mesh": ["73", 0], "segmenter": "pec", "resolution": tex_res, "padding": 1, "weld_distance": 0.0002}}
    p["75"] = {"class_type": "BakeTextureFromVoxel", "inputs": {"mesh": ["74", 0], "voxel_colors": ["70", 0], "texture_size": tex_res, "reference_mesh": ["67", 0]}}
    p["76"] = {"class_type": "BakeNormalMapFromMesh", "inputs": {"low_poly": ["74", 0], "high_poly": ["71", 0], "resolution": tex_res, "cage_distance": 0.05, "ignore_backfaces": True}}
    p["77"] = {"class_type": "BakeAmbientOcclusion", "inputs": {"low_poly": ["74", 0], "high_poly": ["71", 0], "resolution": 512, "samples": 32, "max_distance": 0.71, "strength": 1.0, "bias": 0.01}}
    p["78"] = {
        "class_type": "ApplyTextureToMesh",
        "inputs": {"mesh": ["74", 0], "base_color": ["75", 0], "metallic": ["75", 1], "roughness": ["75", 2], "occlusion": ["77", 0], "normal_map": ["76", 0]},
    }
    p["79"] = {"class_type": "MeshSmoothNormals", "inputs": {"mesh": ["78", 0], "crease_angle": 180.0}}
    out_prefix = f"3d/{prefix}_body_1024" if use_upsample_1024 else f"3d/{prefix}_body_512"
    p["80"] = {"class_type": "SaveGLB", "inputs": {"mesh": ["79", 0], "filename_prefix": out_prefix}}
    return p


def build_staff_prompt(prefix: str = "mage_mv", use_upsample_1024: bool = True):
    """Build single-view Pixal3D INT8 API prompt for standalone staff/weapon prop."""
    p = {
        "1": {"class_type": "LoadImage", "inputs": {"image": f"{prefix}_staff.png"}},
        "2": {"class_type": "LoadBackgroundRemovalModel", "inputs": {"bg_removal_name": "birefnet.safetensors"}},
        "3": {"class_type": "LoadMoGeModel", "inputs": {"model_name": "moge_2_vitl_normal_fp16.safetensors"}},
        "4": {"class_type": "CLIPVisionLoader", "inputs": {"clip_name": "dino_v3_L_naf_fp32.safetensors"}},
        "5": {"class_type": "UNETLoader", "inputs": {"unet_name": "pixal3d_int8_convrot.safetensors", "weight_dtype": "default"}},
        "6": {"class_type": "VAELoader", "inputs": {"vae_name": "trellis_2_shape_vae_bf16.safetensors"}},
        "7": {"class_type": "VAELoader", "inputs": {"vae_name": "trellis_2_texture_vae_bf16.safetensors"}},
        "10": {"class_type": "RemoveBackground", "inputs": {"bg_removal_model": ["2", 0], "image": ["1", 0]}},
        "11": {
            "class_type": "ImageCropToMask",
            "inputs": {"images": ["1", 0], "masks": ["10", 0], "width": 1024, "height": 1024, "pad_factor": 1.1, "grow_mask": 0, "background": "#000000"},
        },
        "12": {
            "class_type": "MoGeInference",
            "inputs": {"moge_model": ["3", 0], "image": ["11", 0], "resolution_level": 9, "fov_x_degrees": 0.0, "batch_size": 4, "force_projection": True, "apply_mask": True, "refine_steps": 3},
        },
        "13": {"class_type": "MoGeGeometryToFOV", "inputs": {"moge_geometry": ["12", 0], "axis": "horizontal", "unit": "degrees"}},
        "14": {"class_type": "Pixal3DConditioning", "inputs": {"clip_vision_model": ["4", 0], "image": ["11", 0], "camera_angle_x": ["13", 0]}},
        "15": {"class_type": "CFGOverride", "inputs": {"model": ["5", 0], "cfg": 1.0, "start_percent": 0.667, "end_percent": 1.0}},
        "16": {"class_type": "RescaleCFG", "inputs": {"model": ["15", 0], "multiplier": 0.7}},
        "17": {"class_type": "ModelSamplingSD3", "inputs": {"model": ["16", 0], "shift": 5.0}},
        "18": {"class_type": "CFGOverride", "inputs": {"model": ["5", 0], "cfg": 1.0, "start_percent": 0.769, "end_percent": 1.0}},
        "19": {"class_type": "RescaleCFG", "inputs": {"model": ["18", 0], "multiplier": 0.5}},
        "20": {"class_type": "EmptyTrellis2LatentStructure", "inputs": {"batch_size": 1}},
        "21": {"class_type": "KSampler", "inputs": {"model": ["17", 0], "seed": 77, "steps": 12, "cfg": 7.5, "sampler_name": "euler", "scheduler": "normal", "positive": ["14", 0], "negative": ["14", 1], "latent_image": ["20", 0], "denoise": 1.0}},
        "22": {"class_type": "VaeDecodeStructureTrellis2", "inputs": {"samples": ["21", 0], "vae": ["6", 0], "resolution": "32"}},
        "23": {"class_type": "Trellis2ShapeStage", "inputs": {"positive": ["14", 0], "negative": ["14", 1], "voxel": ["22", 0]}},
        "24": {"class_type": "KSampler", "inputs": {"model": ["19", 0], "seed": 77, "steps": 20, "cfg": 7.5, "sampler_name": "euler", "scheduler": "normal", "positive": ["23", 0], "negative": ["23", 1], "latent_image": ["23", 2], "denoise": 1.0}},
    }
    if use_upsample_1024:
        p["25"] = {"class_type": "Trellis2UpsampleStage", "inputs": {"positive": ["23", 0], "negative": ["23", 1], "shape_latent": ["24", 0], "vae": ["6", 0], "target_resolution": 1024}}
        p["26"] = {"class_type": "KSampler", "inputs": {"model": ["19", 0], "seed": 77, "steps": 12, "cfg": 7.5, "sampler_name": "euler", "scheduler": "simple", "positive": ["25", 0], "negative": ["25", 1], "latent_image": ["25", 2], "denoise": 1.0}}
        s_pos, s_neg, s_lat = ["25", 0], ["25", 1], ["26", 0]
    else:
        s_pos, s_neg, s_lat = ["23", 0], ["23", 1], ["24", 0]

    p["27"] = {"class_type": "VaeDecodeShapeTrellis", "inputs": {"samples": s_lat, "vae": ["6", 0]}}
    p["28"] = {"class_type": "Trellis2TextureStage", "inputs": {"positive": s_pos, "negative": s_neg, "shape_latent": s_lat}}
    p["29"] = {"class_type": "KSampler", "inputs": {"model": ["5", 0], "seed": 78, "steps": 12, "cfg": 1.0, "sampler_name": "euler", "scheduler": "normal", "positive": ["28", 0], "negative": ["28", 1], "latent_image": ["28", 2], "denoise": 1.0}}
    p["30"] = {"class_type": "VaeDecodeTextureTrellis", "inputs": {"samples": ["29", 0], "vae": ["7", 0], "shape_subdivides": ["27", 1]}}
    p["31"] = {
        "class_type": "RemeshMesh",
        "inputs": {
            "mesh": ["27", 0], "resolution": 256, "sign_mode": "solid", "sign_mode.fill": 20.0, "sign_mode.qef": False,
            "band": 1.0, "project_back": 0.0, "fix_poles": False, "smooth_iters": 1, "drop_small_components": 0.005, "precluster_max_verts": 20000000,
        },
    }
    p["32"] = {"class_type": "DecimateMesh", "inputs": {"mesh": ["31", 0], "target_face_count": 15000, "placement_mode": "midpoint"}}
    p["33"] = {"class_type": "MeshSmoothNormals", "inputs": {"mesh": ["32", 0], "crease_angle": 180.0}}
    p["34"] = {"class_type": "UnwrapMesh", "inputs": {"mesh": ["33", 0], "segmenter": "pec", "resolution": 1024, "padding": 1, "weld_distance": 0.0002}}
    p["35"] = {"class_type": "BakeTextureFromVoxel", "inputs": {"mesh": ["34", 0], "voxel_colors": ["30", 0], "texture_size": 1024, "reference_mesh": ["27", 0]}}
    p["36"] = {"class_type": "BakeNormalMapFromMesh", "inputs": {"low_poly": ["34", 0], "high_poly": ["31", 0], "resolution": 1024, "cage_distance": 0.05, "ignore_backfaces": True}}
    p["37"] = {"class_type": "BakeAmbientOcclusion", "inputs": {"low_poly": ["34", 0], "high_poly": ["31", 0], "resolution": 512, "samples": 32, "max_distance": 0.71, "strength": 1.0, "bias": 0.01}}
    p["38"] = {"class_type": "ApplyTextureToMesh", "inputs": {"mesh": ["34", 0], "base_color": ["35", 0], "metallic": ["35", 1], "roughness": ["35", 2], "occlusion": ["37", 0], "normal_map": ["36", 0]}}
    p["39"] = {"class_type": "MeshSmoothNormals", "inputs": {"mesh": ["38", 0], "crease_angle": 180.0}}
    p["40"] = {"class_type": "SaveGLB", "inputs": {"mesh": ["39", 0], "filename_prefix": f"3d/{prefix}_staff"}}
    return p
