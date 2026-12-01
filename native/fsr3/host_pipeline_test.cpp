// Offline Vulkan pipeline smoke test. This does not replace a PS5 RADV run.
#include "pipelines.hpp"

#include <cstdio>
#include <vector>

int main()
{
    VkApplicationInfo app = {};
    app.sType = VK_STRUCTURE_TYPE_APPLICATION_INFO;
    app.pApplicationName = "FSR3 pipeline smoke test";
    app.apiVersion = VK_API_VERSION_1_1;
    VkInstanceCreateInfo instance_info = {};
    instance_info.sType = VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO;
    instance_info.pApplicationInfo = &app;
    VkInstance instance = VK_NULL_HANDLE;
    VkResult result = vkCreateInstance(&instance_info, nullptr, &instance);
    if (result != VK_SUCCESS) {
        std::fprintf(stderr, "vkCreateInstance failed: %d\n", result);
        return 1;
    }
    uint32_t count = 0;
    result = vkEnumeratePhysicalDevices(instance, &count, nullptr);
    if (result != VK_SUCCESS || count == 0) {
        std::fprintf(stderr, "No Vulkan physical device: %d\n", result);
        vkDestroyInstance(instance, nullptr);
        return 1;
    }
    std::vector<VkPhysicalDevice> physical_devices(count);
    result = vkEnumeratePhysicalDevices(instance, &count, physical_devices.data());
    if (result != VK_SUCCESS) {
        std::fprintf(stderr, "vkEnumeratePhysicalDevices failed: %d\n", result);
        vkDestroyInstance(instance, nullptr);
        return 1;
    }
    VkPhysicalDevice physical = physical_devices[0];
    VkPhysicalDeviceProperties properties = {};
    VkPhysicalDeviceFeatures features = {};
    vkGetPhysicalDeviceProperties(physical, &properties);
    vkGetPhysicalDeviceFeatures(physical, &features);
    uint32_t queue_count = 0;
    vkGetPhysicalDeviceQueueFamilyProperties(physical, &queue_count, nullptr);
    std::vector<VkQueueFamilyProperties> queue_properties(queue_count);
    vkGetPhysicalDeviceQueueFamilyProperties(physical, &queue_count, queue_properties.data());
    uint32_t compute_family = queue_count;
    for (uint32_t i = 0; i < queue_count; ++i) {
        if (queue_properties[i].queueFlags & VK_QUEUE_COMPUTE_BIT) {
            compute_family = i;
            break;
        }
    }
    if (compute_family == queue_count) {
        std::fprintf(stderr, "No compute queue\n");
        vkDestroyInstance(instance, nullptr);
        return 1;
    }
    float priority = 1.0f;
    VkDeviceQueueCreateInfo queue_info = {};
    queue_info.sType = VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO;
    queue_info.queueFamilyIndex = compute_family;
    queue_info.queueCount = 1;
    queue_info.pQueuePriorities = &priority;
    VkDeviceCreateInfo device_info = {};
    device_info.sType = VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO;
    device_info.queueCreateInfoCount = 1;
    device_info.pQueueCreateInfos = &queue_info;
    device_info.pEnabledFeatures = &features;
    VkDevice device = VK_NULL_HANDLE;
    result = vkCreateDevice(physical, &device_info, nullptr, &device);
    if (result != VK_SUCCESS) {
        std::fprintf(stderr, "vkCreateDevice failed: %d\n", result);
        vkDestroyInstance(instance, nullptr);
        return 1;
    }
    Fsr3Pipelines pipelines = {};
    result = fsr3CreatePipelines(device, vkGetDeviceProcAddr, &pipelines);
    if (result == VK_SUCCESS)
        fsr3DestroyPipelines(device, vkGetDeviceProcAddr, &pipelines);
    vkDestroyDevice(device, nullptr);
    vkDestroyInstance(instance, nullptr);
    if (result != VK_SUCCESS) {
        std::fprintf(stderr, "FSR3 pipeline creation failed on %s: %d\n", properties.deviceName, result);
        return 1;
    }
    std::printf("Created all %u FSR3 compute pipelines on %s\n", kFsr3PipelineCount, properties.deviceName);
    return 0;
}
