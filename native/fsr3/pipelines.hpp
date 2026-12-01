#pragma once

#include <vulkan/vulkan.h>

// The array order matches the generated kFsr3Shaders table.
constexpr unsigned kFsr3PipelineCount = 18;

struct Fsr3Pipeline {
    VkDescriptorSetLayout descriptors = VK_NULL_HANDLE;
    VkPipelineLayout layout = VK_NULL_HANDLE;
    VkPipeline pipeline = VK_NULL_HANDLE;
};

struct Fsr3Pipelines {
    Fsr3Pipeline passes[kFsr3PipelineCount] = {};
};

VkResult fsr3CreatePipelines(VkDevice device, PFN_vkGetDeviceProcAddr get_proc, Fsr3Pipelines *out);
void fsr3DestroyPipelines(VkDevice device, PFN_vkGetDeviceProcAddr get_proc, Fsr3Pipelines *pipelines);
