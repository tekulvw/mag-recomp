#pragma once
#include <d3d11.h>
#include <dxgi1_2.h>
#include <wrl/client.h>
#include <cwchar>
#include <cstring>
#include <string>

namespace v212_session {
inline thread_local std::string gpu_observation_error;
inline bool current_input_desktop() {
    wchar_t current[256]{}, input_name[256]{}; DWORD bytes = 0;
    if (!GetUserObjectInformationW(GetThreadDesktop(GetCurrentThreadId()), UOI_NAME, current, sizeof current, &bytes)) return false;
    HDESK input = OpenInputDesktop(0, FALSE, DESKTOP_READOBJECTS);
    if (!input) return false;
    const bool same = GetUserObjectInformationW(input, UOI_NAME, input_name, sizeof input_name, &bytes) &&
        std::wcscmp(current, input_name) == 0;
    CloseDesktop(input); return same;
}
// The caller validates retained process ownership, focus and occlusion before/after.
// Keep the acquired desktop texture private; copy only the requested client rectangle.
inline bool gpu_client_pixels(const RECT& requested, void* pixels) {
    using Microsoft::WRL::ComPtr;
    gpu_observation_error = "no-output-containing-client";
    auto checked = [](HRESULT result, const char* stage) {
        if (FAILED(result)) gpu_observation_error = std::string(stage) + ":" + std::to_string(static_cast<unsigned long>(result));
        return SUCCEEDED(result);
    };
    if (!pixels || !current_input_desktop()) { gpu_observation_error = "inactive-input-desktop"; return false; }
    LARGE_INTEGER began{}; if (!QueryPerformanceCounter(&began)) return false;
    ComPtr<IDXGIFactory1> factory;
    if (!checked(CreateDXGIFactory1(IID_PPV_ARGS(&factory)), "factory")) return false;
    for (UINT adapter_index = 0; adapter_index < 32; ++adapter_index) {
        ComPtr<IDXGIAdapter1> adapter;
        if (FAILED(factory->EnumAdapters1(adapter_index, &adapter))) break;
        for (UINT output_index = 0; output_index < 32; ++output_index) {
            ComPtr<IDXGIOutput> output;
            if (FAILED(adapter->EnumOutputs(output_index, &output))) break;
            DXGI_OUTPUT_DESC display{};
            if (FAILED(output->GetDesc(&display)) || !display.AttachedToDesktop ||
                (display.Rotation != DXGI_MODE_ROTATION_IDENTITY && display.Rotation != DXGI_MODE_ROTATION_UNSPECIFIED) ||
                requested.left < display.DesktopCoordinates.left || requested.top < display.DesktopCoordinates.top ||
                requested.right > display.DesktopCoordinates.right || requested.bottom > display.DesktopCoordinates.bottom) continue;
            ComPtr<ID3D11Device> device; ComPtr<ID3D11DeviceContext> context;
            if (!checked(D3D11CreateDevice(adapter.Get(), D3D_DRIVER_TYPE_UNKNOWN, nullptr, D3D11_CREATE_DEVICE_BGRA_SUPPORT,
                nullptr, 0, D3D11_SDK_VERSION, &device, nullptr, &context), "device")) return false;
            ComPtr<IDXGIOutput1> desktop; ComPtr<IDXGIOutputDuplication> copy;
            if (!checked(output.As(&desktop), "output-interface") || !checked(desktop->DuplicateOutput(device.Get(), &copy), "duplicate")) return false;
            gpu_observation_error = "no-fresh-desktop-frame";
            for (unsigned attempt = 0; attempt < 10; ++attempt) {
                DXGI_OUTDUPL_FRAME_INFO frame{}; ComPtr<IDXGIResource> resource;
                const HRESULT acquired = copy->AcquireNextFrame(50, &frame, &resource);
                if (acquired == DXGI_ERROR_WAIT_TIMEOUT) continue;
                if (!checked(acquired, "acquire")) return false;
                struct ReleaseFrame {
                    IDXGIOutputDuplication* value;
                    ~ReleaseFrame() { value->ReleaseFrame(); }
                } release{copy.Get()};
                if (frame.LastPresentTime.QuadPart < began.QuadPart) continue;
                ComPtr<ID3D11Texture2D> image;
                if (FAILED(resource.As(&image))) return false;
                D3D11_TEXTURE2D_DESC description{}; image->GetDesc(&description);
                if (description.Format != DXGI_FORMAT_B8G8R8A8_UNORM) { gpu_observation_error = "pixel-format:" + std::to_string(description.Format); return false; }
                const UINT width = static_cast<UINT>(requested.right - requested.left);
                const UINT height = static_cast<UINT>(requested.bottom - requested.top);
                const UINT x = static_cast<UINT>(requested.left - display.DesktopCoordinates.left);
                const UINT y = static_cast<UINT>(requested.top - display.DesktopCoordinates.top);
                if (!width || !height || x > description.Width || width > description.Width - x ||
                    y > description.Height || height > description.Height - y) return false;
                D3D11_TEXTURE2D_DESC staging{};
                staging.Width = width; staging.Height = height; staging.MipLevels = 1; staging.ArraySize = 1;
                staging.Format = description.Format; staging.SampleDesc.Count = 1;
                staging.Usage = D3D11_USAGE_STAGING; staging.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
                ComPtr<ID3D11Texture2D> cropped;
                if (!checked(device->CreateTexture2D(&staging, nullptr, &cropped), "staging-texture")) return false;
                D3D11_BOX box{x, y, 0, x + width, y + height, 1};
                context->CopySubresourceRegion(cropped.Get(), 0, 0, 0, 0, image.Get(), 0, &box); context->Flush();
                D3D11_MAPPED_SUBRESOURCE mapped{}; HRESULT result = DXGI_ERROR_WAS_STILL_DRAWING;
                const ULONGLONG until = GetTickCount64() + 250;
                do {
                    result = context->Map(cropped.Get(), 0, D3D11_MAP_READ, D3D11_MAP_FLAG_DO_NOT_WAIT, &mapped);
                    if (result != DXGI_ERROR_WAS_STILL_DRAWING) break;
                    Sleep(5);
                } while (GetTickCount64() < until);
                if (!checked(result, "map")) return false;
                for (UINT row = 0; row < height; ++row)
                    std::memcpy(static_cast<unsigned char*>(pixels) + static_cast<size_t>(row) * width * 4,
                        static_cast<const unsigned char*>(mapped.pData) + static_cast<size_t>(row) * mapped.RowPitch,
                        static_cast<size_t>(width) * 4);
                context->Unmap(cropped.Get(), 0);
                return current_input_desktop();
            }
            return false;
        }
    }
    return false;
}
}
