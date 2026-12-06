#pragma once
#include <cstdint>
#include <exception>

extern "C" void mag_v212_movie_picture_begin(void);
extern "C" void mag_v212_movie_picture_end(uint32_t object, int completed);
extern "C" void mag_v212_movie_picture_command(uint32_t data_ea, uint32_t descriptor, uint32_t offset);

// The original binder keeps its returns and guest calls. A throwing guest call
// releases the selected token without publishing an unfinished descriptor.
class V212MoviePictureScope {
    uint32_t object;
    int exceptions;
public:
    explicit V212MoviePictureScope(uint32_t ea)
        : object(ea), exceptions(std::uncaught_exceptions()) { mag_v212_movie_picture_begin(); }
    ~V212MoviePictureScope() { mag_v212_movie_picture_end(object, std::uncaught_exceptions()==exceptions); }
    V212MoviePictureScope(const V212MoviePictureScope&) = delete;
    V212MoviePictureScope& operator=(const V212MoviePictureScope&) = delete;
};
