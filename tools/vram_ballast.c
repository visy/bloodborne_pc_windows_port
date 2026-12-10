/* Test aid: holds N MiB of device-local video memory (kept resident by touching it every 200 ms),
 * so a game on a big card sees the budget and the real memory pressure of a small one.
 *   vram_ballast.exe <MiB> [seconds]     (seconds 0 or absent: until killed)
 * Build: gcc -O2 -I<deps>/vkheaders tools/vram_ballast.c -o vram_ballast.exe -lvulkan-1 */
#include <stdio.h>
#include <stdlib.h>
#include <windows.h>
#include <vulkan/vulkan.h>

#define CHUNK (256ull << 20)
#define MAXC 64
int main(int argc, char** argv) {
    unsigned long long mib = argc > 1 ? strtoull(argv[1], 0, 10) : 0;
    int secs = argc > 2 ? atoi(argv[2]) : 0;
    VkApplicationInfo app = {VK_STRUCTURE_TYPE_APPLICATION_INFO, 0, "ballast", 1, "ballast", 1, VK_API_VERSION_1_1};
    VkInstanceCreateInfo ici = {VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO, 0, 0, &app};
    VkInstance inst; if (vkCreateInstance(&ici, 0, &inst)) return 2;
    uint32_t n = 0; vkEnumeratePhysicalDevices(inst, &n, 0);
    VkPhysicalDevice devs[8]; if (n > 8) n = 8; vkEnumeratePhysicalDevices(inst, &n, devs);
    VkPhysicalDevice pd = 0; VkDeviceSize best = 0;
    for (uint32_t i = 0; i < n; ++i) {
        VkPhysicalDeviceMemoryProperties mp; vkGetPhysicalDeviceMemoryProperties(devs[i], &mp);
        for (uint32_t h = 0; h < mp.memoryHeapCount; ++h)
            if ((mp.memoryHeaps[h].flags & VK_MEMORY_HEAP_DEVICE_LOCAL_BIT) && mp.memoryHeaps[h].size > best) { best = mp.memoryHeaps[h].size; pd = devs[i]; }
    }
    if (!pd) return 3;
    float prio = 1; VkDeviceQueueCreateInfo qci = {VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO, 0, 0, 0, 1, &prio};
    VkDeviceCreateInfo dci = {VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO, 0, 0, 1, &qci};
    uint32_t qn = 0; vkGetPhysicalDeviceQueueFamilyProperties(pd, &qn, 0);
    VkQueueFamilyProperties qp[16]; if (qn > 16) qn = 16; vkGetPhysicalDeviceQueueFamilyProperties(pd, &qn, qp);
    for (uint32_t i = 0; i < qn; ++i) if (qp[i].queueFlags & (VK_QUEUE_COMPUTE_BIT | VK_QUEUE_GRAPHICS_BIT)) { qci.queueFamilyIndex = i; break; }
    VkDevice dev; if (vkCreateDevice(pd, &dci, 0, &dev)) return 4;
    VkQueue q; vkGetDeviceQueue(dev, qci.queueFamilyIndex, 0, &q);
    VkCommandPoolCreateInfo pci = {VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO, 0, VK_COMMAND_POOL_CREATE_RESET_COMMAND_BUFFER_BIT, qci.queueFamilyIndex};
    VkCommandPool pool; vkCreateCommandPool(dev, &pci, 0, &pool);
    VkPhysicalDeviceMemoryProperties mp; vkGetPhysicalDeviceMemoryProperties(pd, &mp);
    VkBuffer bufs[MAXC]; int count = 0;
    unsigned long long left = mib << 20;
    while (left && count < MAXC) {
        VkDeviceSize sz = left < CHUNK ? left : CHUNK;
        VkBufferCreateInfo bci = {VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO, 0, 0, sz, VK_BUFFER_USAGE_TRANSFER_DST_BIT};
        if (vkCreateBuffer(dev, &bci, 0, &bufs[count])) break;
        VkMemoryRequirements mr; vkGetBufferMemoryRequirements(dev, bufs[count], &mr);
        uint32_t type = ~0u;
        for (uint32_t t = 0; t < mp.memoryTypeCount; ++t)
            if ((mr.memoryTypeBits & (1u << t)) && (mp.memoryTypes[t].propertyFlags & VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT) && !(mp.memoryTypes[t].propertyFlags & VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT)) { type = t; break; }
        VkMemoryAllocateInfo mai = {VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO, 0, mr.size, type};
        VkDeviceMemory mem; if (type == ~0u || vkAllocateMemory(dev, &mai, 0, &mem)) { printf("allocation failed at %d chunks\n", count); break; }
        vkBindBufferMemory(dev, bufs[count], mem, 0);
        ++count; left -= sz;
    }
    printf("ballast: %d chunks (%llu MiB) held\n", count, (unsigned long long)count * (CHUNK >> 20)); fflush(stdout);
    VkCommandBuffer cb; VkCommandBufferAllocateInfo cai = {VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO, 0, pool, VK_COMMAND_BUFFER_LEVEL_PRIMARY, 1};
    vkAllocateCommandBuffers(dev, &cai, &cb);
    VkFenceCreateInfo fci = {VK_STRUCTURE_TYPE_FENCE_CREATE_INFO}; VkFence fence; vkCreateFence(dev, &fci, 0, &fence);
    DWORD end = secs ? GetTickCount() + secs * 1000 : 0; int first = 1;
    for (;;) {
        VkCommandBufferBeginInfo bi = {VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO, 0, VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT};
        vkResetCommandBuffer(cb, 0); vkBeginCommandBuffer(cb, &bi);
        for (int i = 0; i < count; ++i) vkCmdFillBuffer(cb, bufs[i], 0, first ? VK_WHOLE_SIZE : 4, 0x5a5a5a5a);
        vkEndCommandBuffer(cb);
        VkSubmitInfo si = {VK_STRUCTURE_TYPE_SUBMIT_INFO, 0, 0, 0, 0, 1, &cb};
        vkQueueSubmit(q, 1, &si, fence); vkWaitForFences(dev, 1, &fence, 1, ~0ull); vkResetFences(dev, 1, &fence);
        first = 0; Sleep(200);
        if (end && (int)(GetTickCount() - end) > 0) break;
    }
    return 0;
}
