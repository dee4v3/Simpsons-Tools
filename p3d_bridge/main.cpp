//=============================================================================
// p3d_bridge - 32-bit Pure3D / SHAR toollib interchange CLI for Blender 4.3+
//
// Commands:
//   p3d_bridge inspect <input.p3d>
//   p3d_bridge unpack  <input.p3d> <out_dir> [--no-textures]
//   p3d_bridge pack    <in_dir> <output.p3d> [--base <original.p3d>]
//=============================================================================

#define _CRT_SECURE_NO_WARNINGS
#define WIN32_LEAN_AND_MEAN
#include <windows.h>

#include <algorithm>
#include <cctype>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <functional>
#include <map>
#include <set>
#include <sstream>
#include <string>
#include <vector>

#include <toollib.hpp>
#include <ChunkManip.hpp>
#include <tlFileByteStream.hpp>
#include <tlPrimGroupMesh.hpp>
#include <tlPrimGroup.hpp>
#include <tlVertex.hpp>
#include <tlShader.hpp>
#include <tlShaderChunk.hpp>
#include <tlTexture.hpp>
#include <tlTextureChunk.hpp>
#include <tlImage.hpp>
#include <tlCollisionObject.hpp>
#include <tlCollisionObjectChunk.hpp>
#include <tlScenegraph.hpp>
#include <tlScenegraphChunk.hpp>
#include <tlObjectAttributeChunk.hpp>
#include <tlSkeleton.hpp>
#include <tlCompositeDrawable.hpp>
#include <tlMatrix.hpp>
#include <tlFourCC.hpp>
#include <pddi/pddienum.hpp>
#include <srrchunks.h>

#include "json_mini.hpp"

//-----------------------------------------------------------------------------
// Helpers
//-----------------------------------------------------------------------------

static void EnsureDir(const std::string& dir)
{
    if (dir.empty()) return;
    std::string cur;
    for (size_t i = 0; i < dir.size(); ++i)
    {
        char c = dir[i];
        cur.push_back(c);
        if ((c == '\\' || c == '/') && cur.size() > 3)
        {
            CreateDirectoryA(cur.c_str(), nullptr);
        }
    }
    CreateDirectoryA(dir.c_str(), nullptr);
}

static std::string JoinPath(const std::string& a, const std::string& b)
{
    if (a.empty()) return b;
    char last = a.back();
    if (last == '\\' || last == '/') return a + b;
    return a + "\\" + b;
}

static std::string SanitizeFilename(const std::string& name)
{
    std::string out;
    out.reserve(name.size());
    for (unsigned char c : name)
    {
        if (std::isalnum(c) || c == '_' || c == '-' || c == '.')
            out.push_back(static_cast<char>(c));
        else
            out.push_back('_');
    }
    if (out.empty()) out = "unnamed";
    return out;
}

static std::string HexId(unsigned int id)
{
    char buf[16];
    std::snprintf(buf, sizeof(buf), "0x%08x", id);
    return buf;
}

static std::string FourCCToStr(unsigned long code)
{
    tlFourCC fcc(static_cast<unsigned int>(code));
    const char* s = fcc.AsChar();
    std::string res;
    for (int i = 0; i < 4; ++i)
    {
        if (s[i] >= 0x20 && s[i] < 0x7f) res.push_back(s[i]);
    }
    return res;
}

static unsigned long StrToFourCC(const std::string& s)
{
    char c[4] = { ' ', ' ', ' ', ' ' };
    for (size_t i = 0; i < 4 && i < s.size(); ++i) c[i] = s[i];
    tlFourCC fcc(c[0], c[1], c[2], c[3]);
    return static_cast<unsigned long>(static_cast<unsigned int>(fcc));
}

static JsonValue PointToJson(const tlPoint& p)
{
    JsonValue a = JsonValue::MakeArray();
    a.Push(p.x);
    a.Push(p.y);
    a.Push(p.z);
    return a;
}

static tlPoint JsonToPoint(const JsonValue* v, tlPoint def = tlPoint(0, 0, 0))
{
    if (!v || v->type != JsonValue::Array || v->arr.size() < 3) return def;
    return tlPoint(v->arr[0].AsFloat(), v->arr[1].AsFloat(), v->arr[2].AsFloat());
}

static JsonValue MatrixToJson(const tlMatrix& m)
{
    JsonValue a = JsonValue::MakeArray();
    for (int r = 0; r < 4; ++r)
        for (int c = 0; c < 4; ++c)
            a.Push(m.element[r][c]);
    return a;
}

static tlMatrix JsonToMatrix(const JsonValue* v)
{
    tlMatrix m;
    m.IdentityMatrix();
    if (!v || v->type != JsonValue::Array || v->arr.size() < 16) return m;
    for (int r = 0; r < 4; ++r)
        for (int c = 0; c < 4; ++c)
            m.element[r][c] = v->arr[r * 4 + c].AsFloat();
    return m;
}

static std::string ImageFormatToStr(tlImageFormat fmt)
{
    switch (fmt)
    {
        case IMG_PNG:  return "PNG";
        case IMG_TGA:  return "TGA";
        case IMG_BMP:  return "BMP";
        case IMG_DXT:  return "DXT";
        case IMG_DXT1: return "DXT1";
        case IMG_DXT3: return "DXT3";
        case IMG_DXT5: return "DXT5";
        case IMG_RAW:  return "RAW";
        default:       return "PNG";
    }
}

static tlImageFormat StrToImageFormat(const std::string& s)
{
    if (s == "DXT1") return IMG_DXT1;
    if (s == "DXT3") return IMG_DXT3;
    if (s == "DXT5") return IMG_DXT5;
    if (s == "TGA")  return IMG_TGA;
    if (s == "BMP")  return IMG_BMP;
    return IMG_PNG;
}

static tlTextureFormat ImageFmtToTexType(tlImageFormat fmt, bool palettized)
{
    switch (fmt)
    {
        case IMG_DXT1: return TEXTYPE_DXT1;
        case IMG_DXT3: return TEXTYPE_DXT3;
        case IMG_DXT5: return TEXTYPE_DXT5;
        default:       return palettized ? TEXTYPE_PALETTIZED : TEXTYPE_RGB;
    }
}

static std::string ReadTextFile(const std::string& path)
{
    std::ifstream ifs(path, std::ios::binary);
    if (!ifs) throw std::runtime_error("Could not open file for reading: " + path);
    std::ostringstream ss;
    ss << ifs.rdbuf();
    return ss.str();
}

static void WriteTextFile(const std::string& path, const std::string& content)
{
    std::ofstream ofs(path, std::ios::binary);
    if (!ofs) throw std::runtime_error("Could not open file for writing: " + path);
    ofs.write(content.data(), static_cast<std::streamsize>(content.size()));
}

//-----------------------------------------------------------------------------
// Binary buffer accumulator for geometry.bin
//-----------------------------------------------------------------------------

class BinWriter
{
    std::vector<unsigned char> buf;

    void Align4()
    {
        while (buf.size() % 4 != 0) buf.push_back(0);
    }

public:
    size_t AppendFloats(const std::vector<float>& data)
    {
        Align4();
        size_t offset = buf.size();
        if (!data.empty())
        {
            const unsigned char* p = reinterpret_cast<const unsigned char*>(data.data());
            buf.insert(buf.end(), p, p + data.size() * sizeof(float));
        }
        return offset;
    }

    size_t AppendUInt32s(const std::vector<unsigned int>& data)
    {
        Align4();
        size_t offset = buf.size();
        if (!data.empty())
        {
            const unsigned char* p = reinterpret_cast<const unsigned char*>(data.data());
            buf.insert(buf.end(), p, p + data.size() * sizeof(unsigned int));
        }
        return offset;
    }

    void Save(const std::string& path) const
    {
        std::ofstream ofs(path, std::ios::binary);
        if (!ofs) throw std::runtime_error("Could not write binary buffer: " + path);
        if (!buf.empty())
            ofs.write(reinterpret_cast<const char*>(buf.data()), static_cast<std::streamsize>(buf.size()));
    }
};

//-----------------------------------------------------------------------------
// Scenegraph instance matrix collector (from tlInstancesChunk -> tlScenegraphChunk)
//-----------------------------------------------------------------------------

static void CollectScenegraphTransforms(tlDataChunk* chunk, const tlMatrix& parentMat, std::vector<tlMatrix>& outMatrices)
{
    if (!chunk) return;
    tlMatrix curMat = parentMat;
    if (chunk->ID() == Pure3D::SceneGraph::TRANSFORM)
    {
        auto* tc = dynamic_cast<tlScenegraphTransformChunk*>(chunk);
        if (tc)
        {
            curMat = tc->GetTransform() * parentMat;
        }
    }
    else if (chunk->ID() == Pure3D::SceneGraph::DRAWABLE)
    {
        outMatrices.push_back(curMat);
    }

    for (int i = 0; i < chunk->SubChunkCount(); ++i)
    {
        CollectScenegraphTransforms(chunk->GetSubChunk(i), curMat, outMatrices);
    }
}

//-----------------------------------------------------------------------------
// Collision volume tree <-> JSON
//-----------------------------------------------------------------------------

static JsonValue SerializeCollisionVolume(tlCollisionVolume* vol)
{
    JsonValue j = JsonValue::MakeObject();
    if (!vol) return j;

    j["position"] = PointToJson(vol->mPosition);
    j["obj_ref_index"] = vol->ObjRefIndex();
    j["owner_index"] = vol->OwnerIndex();

    switch (vol->Type())
    {
        case SphereVolumeType:
        {
            auto* sv = static_cast<tlSphereVolume*>(vol);
            j["type"] = "sphere";
            j["radius"] = sv->mSphereRadius;
            break;
        }
        case CylinderVolumeType:
        case CapsuleVolumeType:
        {
            auto* cv = static_cast<tlCylinderVolume*>(vol);
            j["type"] = cv->mFlatEnd ? "cylinder" : "capsule";
            j["axis"] = PointToJson(cv->mAxis);
            j["length"] = cv->mLength;
            j["radius"] = cv->mCylinderRadius;
            j["flat_end"] = cv->mFlatEnd;
            break;
        }
        case OBBoxVolumeType:
        {
            auto* bv = static_cast<tlOBBoxVolume*>(vol);
            j["type"] = "obbox";
            JsonValue axes = JsonValue::MakeArray();
            axes.Push(PointToJson(bv->mAxis[0]));
            axes.Push(PointToJson(bv->mAxis[1]));
            axes.Push(PointToJson(bv->mAxis[2]));
            j["axes"] = axes;
            JsonValue lengths = JsonValue::MakeArray();
            lengths.Push(bv->mLength[0]);
            lengths.Push(bv->mLength[1]);
            lengths.Push(bv->mLength[2]);
            j["lengths"] = lengths;
            break;
        }
        case WallVolumeType:
        {
            auto* wv = static_cast<tlWallVolume*>(vol);
            j["type"] = "wall";
            j["normal"] = PointToJson(wv->mNormal);
            break;
        }
        case BBoxVolumeType:
        default:
        {
            j["type"] = "bbox";
            break;
        }
    }

    JsonValue children = JsonValue::MakeArray();
    TList<tlCollisionVolume*>& subs = vol->SubVolume();
    for (int i = 0; i < subs.GetSize(); ++i)
    {
        children.Push(SerializeCollisionVolume(subs[i]));
    }
    if (!children.arr.empty()) j["children"] = children;
    return j;
}

static tlCollisionVolume* DeserializeCollisionVolume(const JsonValue& j)
{
    std::string type = j.Get("type") ? j.Get("type")->AsString("bbox") : "bbox";
    tlPoint pos = JsonToPoint(j.Get("position"));
    tlCollisionVolume* vol = nullptr;

    if (type == "sphere")
    {
        float r = j.Get("radius") ? j.Get("radius")->AsFloat(1.0f) : 1.0f;
        vol = new tlSphereVolume(pos, r);
    }
    else if (type == "cylinder" || type == "capsule")
    {
        tlPoint axis = JsonToPoint(j.Get("axis"), tlPoint(0, 1, 0));
        float len = j.Get("length") ? j.Get("length")->AsFloat(1.0f) : 1.0f;
        float rad = j.Get("radius") ? j.Get("radius")->AsFloat(0.5f) : 0.5f;
        bool flat = j.Get("flat_end") ? j.Get("flat_end")->AsBool(type == "cylinder") : (type == "cylinder");
        vol = new tlCylinderVolume(pos, axis, len, rad, flat);
    }
    else if (type == "obbox")
    {
        tlPoint a0(1, 0, 0), a1(0, 1, 0), a2(0, 0, 1);
        float l0 = 1.0f, l1 = 1.0f, l2 = 1.0f;
        if (const JsonValue* axes = j.Get("axes"))
        {
            if (axes->type == JsonValue::Array && axes->arr.size() >= 3)
            {
                a0 = JsonToPoint(&axes->arr[0], a0);
                a1 = JsonToPoint(&axes->arr[1], a1);
                a2 = JsonToPoint(&axes->arr[2], a2);
            }
        }
        if (const JsonValue* lens = j.Get("lengths"))
        {
            if (lens->type == JsonValue::Array && lens->arr.size() >= 3)
            {
                l0 = lens->arr[0].AsFloat(1.0f);
                l1 = lens->arr[1].AsFloat(1.0f);
                l2 = lens->arr[2].AsFloat(1.0f);
            }
        }
        vol = new tlOBBoxVolume(pos, a0, a1, a2, l0, l1, l2);
    }
    else if (type == "wall")
    {
        tlPoint n = JsonToPoint(j.Get("normal"), tlPoint(0, 1, 0));
        vol = new tlWallVolume(pos, n);
    }
    else
    {
        auto* bb = new tlBBoxVolume();
        bb->mPosition = pos;
        bb->mBuildExternally = true;
        vol = bb;
    }

    if (j.Get("obj_ref_index")) vol->SetObjRefIndex(j.Get("obj_ref_index")->AsInt(0));
    if (j.Get("owner_index")) vol->SetOwnerIndex(j.Get("owner_index")->AsInt(0));

    if (const JsonValue* children = j.Get("children"))
    {
        if (children->type == JsonValue::Array)
        {
            for (const auto& ch : children->arr)
            {
                vol->AddSubVolume(DeserializeCollisionVolume(ch));
            }
        }
    }
    return vol;
}

//-----------------------------------------------------------------------------
// INSPECT command
//-----------------------------------------------------------------------------

static int CmdInspect(const std::string& inputPath)
{
    tlFile input(new tlFileByteStream(inputPath.c_str(), omREAD), tlFile::FROMFILE);
    if (!input.IsOpen())
    {
        std::fprintf(stderr, "Error: could not open %s\n", inputPath.c_str());
        return 1;
    }

    tlDataChunk* root = new tlDataChunk(&input);
    input.Close();

    JsonValue out = JsonValue::MakeObject();
    out["file"] = inputPath;
    out["subchunk_count"] = root->SubChunkCount();

    std::map<std::string, int> counts;
    JsonValue chunks = JsonValue::MakeArray();

    for (int i = 0; i < root->SubChunkCount(); ++i)
    {
        tlDataChunk* ch = root->GetSubChunk(i);
        std::string typeName = ch->GetType() ? ch->GetType() : "Unknown";
        counts[typeName]++;

        JsonValue item = JsonValue::MakeObject();
        item["index"] = i;
        item["id"] = HexId(ch->ID());
        item["type"] = typeName;
        item["name"] = ch->GetName() ? ch->GetName() : "";
        item["subchunks"] = ch->SubChunkCount();
        chunks.Push(item);
    }

    JsonValue summary = JsonValue::MakeObject();
    for (const auto& kv : counts) summary[kv.first] = kv.second;
    out["summary"] = summary;
    out["chunks"] = chunks;

    std::printf("%s\n", out.Dump(2).c_str());
    delete root;
    return 0;
}

//-----------------------------------------------------------------------------
// UNPACK command
//-----------------------------------------------------------------------------

struct UnpackContext
{
    std::string outDir;
    std::string texDir;
    bool extractTextures = true;
    BinWriter bin;

    JsonValue textures = JsonValue::MakeArray();
    JsonValue shaders = JsonValue::MakeArray();
    JsonValue meshes = JsonValue::MakeArray();
    JsonValue collisions = JsonValue::MakeArray();
    JsonValue locators = JsonValue::MakeArray();
    JsonValue intersections = JsonValue::MakeArray();
    JsonValue roadSegDatas = JsonValue::MakeArray();
    JsonValue roads = JsonValue::MakeArray();
    JsonValue fences = JsonValue::MakeArray();
    JsonValue pedpaths = JsonValue::MakeArray();
    JsonValue splines = JsonValue::MakeArray();
    JsonValue skeletons = JsonValue::MakeArray();

    std::map<std::string, std::vector<tlMatrix>> skeletonJointWorlds;
    std::map<std::string, std::vector<std::string>> skeletonJointNames;
    std::map<std::string, std::vector<tlMatrix>> compositePropInstances;

    std::set<std::string> seenTextures;
    std::set<std::string> seenShaders;
    std::map<std::string, int> pngNameCounter;

    void UnpackTexture(tlDataChunk* ch)
    {
        auto* tc = dynamic_cast<tlTextureChunk*>(ch);
        if (!tc) return;
        std::string name = tc->GetName() ? tc->GetName() : "";
        if (seenTextures.count(name)) return;
        seenTextures.insert(name);

        tlTexture tex(ch);
        JsonValue j = JsonValue::MakeObject();
        j["name"] = name;
        j["width"] = tex.GetWidth();
        j["height"] = tex.GetHeight();
        j["alpha_depth"] = tex.GetAlphaDepth();
        j["texture_type"] = tex.GetTextureType();
        j["num_mipmaps"] = tex.GetImageCount();

        if (tex.GetImageCount() > 0 && tex.GetImage(0))
        {
            tlImage* img = tex.GetImage(0);
            j["format"] = ImageFormatToStr(img->GetFormat());
            j["bpp"] = img->GetBpp();
            j["palettized"] = img->IsPalettized();
            j["has_alpha"] = img->HasAlpha();

            if (extractTextures)
            {
                std::string base = SanitizeFilename(name);
                // Avoid case-insensitive collisions on Windows
                std::string lower = base;
                std::transform(lower.begin(), lower.end(), lower.begin(), [](unsigned char c) { return static_cast<char>(std::tolower(c)); });
                int dup = pngNameCounter[lower]++;
                std::string fileName = (dup == 0 ? base : base + "_" + std::to_string(dup)) + ".png";
                std::string relPath = "textures/" + fileName;
                std::string fullPath = JoinPath(texDir, fileName);

                tlImage copy(*img);
                copy.Convert(32, false, true);
                if (copy.Save(IMG_PNG, fullPath.c_str()))
                {
                    j["png"] = relPath;
                }
            }
        }
        textures.Push(j);
    }

    void UnpackShader(tlDataChunk* ch)
    {
        auto* sc = dynamic_cast<tlShaderChunk*>(ch);
        if (!sc) return;
        std::string name = sc->GetName() ? sc->GetName() : "";
        if (seenShaders.count(name)) return;
        seenShaders.insert(name);

        JsonValue j = JsonValue::MakeObject();
        j["name"] = name;
        j["pddi_shader"] = sc->GetPddiShaderName() ? sc->GetPddiShaderName() : "simple";
        j["translucent"] = (sc->HasTranslucency() != 0);
        j["vertex_needs"] = sc->VertexNeeds();
        j["vertex_mask"] = sc->VertexMask();

        JsonValue texParams = JsonValue::MakeObject();
        JsonValue intParams = JsonValue::MakeObject();
        JsonValue floatParams = JsonValue::MakeObject();
        JsonValue colourParams = JsonValue::MakeObject();
        JsonValue vectorParams = JsonValue::MakeObject();

        for (int i = 0; i < sc->SubChunkCount(); ++i)
        {
            tlDataChunk* sub = sc->GetSubChunk(i);
            switch (sub->ID())
            {
                case Pure3D::Shader::TEXTURE_PARAM:
                {
                    auto* p = dynamic_cast<tlShaderTextureParamChunk*>(sub);
                    if (p) texParams[FourCCToStr(p->GetParam())] = p->GetValue() ? p->GetValue() : "";
                    break;
                }
                case Pure3D::Shader::INT_PARAM:
                {
                    auto* p = dynamic_cast<tlShaderIntParamChunk*>(sub);
                    if (p) intParams[FourCCToStr(p->GetParam())] = p->GetValue();
                    break;
                }
                case Pure3D::Shader::FLOAT_PARAM:
                {
                    auto* p = dynamic_cast<tlShaderFloatParamChunk*>(sub);
                    if (p) floatParams[FourCCToStr(p->GetParam())] = p->GetValue();
                    break;
                }
                case Pure3D::Shader::COLOUR_PARAM:
                {
                    auto* p = dynamic_cast<tlShaderColourParamChunk*>(sub);
                    if (p)
                    {
                        tlColour c(p->GetValue());
                        JsonValue ca = JsonValue::MakeArray();
                        ca.Push(c.red);
                        ca.Push(c.green);
                        ca.Push(c.blue);
                        ca.Push(c.alpha);
                        colourParams[FourCCToStr(p->GetParam())] = ca;
                    }
                    break;
                }
                case Pure3D::Shader::VECTOR_PARAM:
                {
                    auto* p = dynamic_cast<tlShaderVectorParamChunk*>(sub);
                    if (p) vectorParams[FourCCToStr(p->GetParam())] = PointToJson(p->GetValue());
                    break;
                }
                default:
                    break;
            }
        }

        j["tex_params"] = texParams;
        j["int_params"] = intParams;
        j["float_params"] = floatParams;
        j["colour_params"] = colourParams;
        j["vector_params"] = vectorParams;
        shaders.Push(j);
    }

    void UnpackMesh(tlDataChunk* ch, const std::string& dsgType, const std::string& wrapperName,
                    unsigned long hasAlpha, const std::vector<tlMatrix>& instances)
    {
        tlPrimGroupMesh mesh(ch);
        JsonValue j = JsonValue::MakeObject();
        std::string meshName = mesh.GetName() ? mesh.GetName() : "";
        j["name"] = meshName;
        j["dsg_type"] = dsgType;
        if (!wrapperName.empty()) j["wrapper_name"] = wrapperName;
        j["has_alpha"] = (hasAlpha != 0);
        j["cast_shadow"] = mesh.CastShadow();

        const std::vector<tlMatrix>* effectiveInsts = &instances;
        auto cit = compositePropInstances.find(meshName);
        if (instances.empty() && cit != compositePropInstances.end() && !cit->second.empty())
        {
            effectiveInsts = &cit->second;
        }
        if (!effectiveInsts->empty())
        {
            JsonValue instArr = JsonValue::MakeArray();
            for (const auto& m : *effectiveInsts) instArr.Push(MatrixToJson(m));
            j["instances"] = instArr;
        }

        JsonValue pgs = JsonValue::MakeArray();
        for (int i = 0; i < mesh.NumPrimGroups(); ++i)
        {
            tlPrimGroup* pg = mesh.GetPrimGroup(i);
            if (!pg || !pg->HasTriangles()) continue;

            int vCount = pg->GetVertexCount();
            int tCount = pg->GetTriangleCount();
            if (vCount <= 0 || tCount <= 0) continue;

            unsigned long vType = pg->GetVertexType();
            bool hasNormals = (vType & PDDI_V_NORMAL) != 0;
            bool hasColour = ((vType & PDDI_V_COLOUR) != 0) || ((vType & PDDI_V_COLOUR2) != 0);
            int numUVs = static_cast<int>(vType & 0x0f);
            if (numUVs > 2) numUVs = 2;

            std::vector<float> posBuf;
            posBuf.reserve(static_cast<size_t>(vCount) * 3);
            std::vector<float> normBuf;
            if (hasNormals) normBuf.reserve(static_cast<size_t>(vCount) * 3);
            std::vector<float> colBuf;
            if (hasColour) colBuf.reserve(static_cast<size_t>(vCount) * 4);
            std::vector<float> uv0Buf, uv1Buf;
            if (numUVs >= 1) uv0Buf.reserve(static_cast<size_t>(vCount) * 2);
            if (numUVs >= 2) uv1Buf.reserve(static_cast<size_t>(vCount) * 2);

            for (int v = 0; v < vCount; ++v)
            {
                const tlVertex* vert = pg->GetVertex(v);
                const tlPoint& pt = vert->GetCoord();
                posBuf.push_back(pt.x);
                posBuf.push_back(pt.y);
                posBuf.push_back(pt.z);

                if (hasNormals)
                {
                    const tlPoint& n = vert->GetNormal();
                    normBuf.push_back(n.x);
                    normBuf.push_back(n.y);
                    normBuf.push_back(n.z);
                }
                if (hasColour)
                {
                    const tlColour& c = vert->GetColour(0);
                    colBuf.push_back(c.red);
                    colBuf.push_back(c.green);
                    colBuf.push_back(c.blue);
                    colBuf.push_back(c.alpha);
                }
                if (numUVs >= 1)
                {
                    const tlUV& uv = vert->GetUV(0);
                    uv0Buf.push_back(uv.u);
                    uv0Buf.push_back(uv.v);
                }
                if (numUVs >= 2)
                {
                    const tlUV& uv = vert->GetUV(1);
                    uv1Buf.push_back(uv.u);
                    uv1Buf.push_back(uv.v);
                }
            }

            std::vector<unsigned int> idxBuf;
            idxBuf.reserve(static_cast<size_t>(tCount) * 3);
            for (int t = 0; t < tCount; ++t)
            {
                unsigned int i0 = 0, i1 = 0, i2 = 0;
                pg->GetTriangle(t, &i0, &i1, &i2);
                if (i0 < static_cast<unsigned int>(vCount) &&
                    i1 < static_cast<unsigned int>(vCount) &&
                    i2 < static_cast<unsigned int>(vCount) &&
                    i0 != i1 && i1 != i2 && i0 != i2)
                {
                    idxBuf.push_back(i0);
                    idxBuf.push_back(i1);
                    idxBuf.push_back(i2);
                }
            }

            if (idxBuf.empty()) continue;

            JsonValue pgj = JsonValue::MakeObject();
            pgj["shader"] = pg->GetShader() ? pg->GetShader() : "";
            pgj["vertex_type"] = vType;
            pgj["vertex_count"] = vCount;
            pgj["tri_count"] = static_cast<int>(idxBuf.size() / 3);
            pgj["pos_offset"] = static_cast<unsigned long>(bin.AppendFloats(posBuf));
            pgj["idx_offset"] = static_cast<unsigned long>(bin.AppendUInt32s(idxBuf));
            if (hasNormals) pgj["norm_offset"] = static_cast<unsigned long>(bin.AppendFloats(normBuf));
            if (hasColour)  pgj["col_offset"] = static_cast<unsigned long>(bin.AppendFloats(colBuf));
            if (numUVs >= 1) pgj["uv0_offset"] = static_cast<unsigned long>(bin.AppendFloats(uv0Buf));
            if (numUVs >= 2) pgj["uv1_offset"] = static_cast<unsigned long>(bin.AppendFloats(uv1Buf));
            pgs.Push(pgj);
        }

        if (!pgs.arr.empty())
        {
            j["primgroups"] = pgs;
            meshes.Push(j);
        }
    }

    void UnpackIntersectDSG(tlDataChunk* ch, int idxHint)
    {
        auto* ic = dynamic_cast<tlIntersectDSGChunk*>(ch);
        if (!ic) return;

        unsigned long nPos = ic->GetNumPositions();
        unsigned long nIdx = ic->GetNumIndices();
        if (nPos == 0 || nIdx < 3) return;

        std::vector<float> posBuf;
        posBuf.reserve(nPos * 3);
        tlPoint* pts = ic->GetPositions();
        for (unsigned long i = 0; i < nPos; ++i)
        {
            posBuf.push_back(pts[i].x);
            posBuf.push_back(pts[i].y);
            posBuf.push_back(pts[i].z);
        }

        std::vector<unsigned int> idxBuf;
        idxBuf.reserve(nIdx);
        unsigned long* inds = ic->GetIndices();
        for (unsigned long i = 0; i + 2 < nIdx; i += 3)
        {
            idxBuf.push_back(static_cast<unsigned int>(inds[i]));
            idxBuf.push_back(static_cast<unsigned int>(inds[i + 1]));
            idxBuf.push_back(static_cast<unsigned int>(inds[i + 2]));
        }

        JsonValue pgj = JsonValue::MakeObject();
        pgj["shader"] = "";
        pgj["vertex_type"] = static_cast<unsigned long>(PDDI_V_POSITION);
        pgj["vertex_count"] = nPos;
        pgj["tri_count"] = static_cast<int>(idxBuf.size() / 3);
        pgj["pos_offset"] = static_cast<unsigned long>(bin.AppendFloats(posBuf));
        pgj["idx_offset"] = static_cast<unsigned long>(bin.AppendUInt32s(idxBuf));

        JsonValue pgs = JsonValue::MakeArray();
        pgs.Push(pgj);

        JsonValue j = JsonValue::MakeObject();
        j["name"] = "IntersectDSG_" + std::to_string(idxHint);
        j["dsg_type"] = "intersect_dsg";
        j["primgroups"] = pgs;
        meshes.Push(j);
    }

    void UnpackCollision(tlDataChunk* ch, const std::string& dsgType = "collision", const std::string& ownerWrapper = "", const std::vector<tlMatrix>& instances = {})
    {
        tlCollisionObject col(ch);
        JsonValue j = JsonValue::MakeObject();
        std::string colName = col.GetName() ? col.GetName() : "";
        j["name"] = colName;
        j["dsg_type"] = dsgType;
        if (skeletonJointWorlds.count(colName)) j["skeleton"] = colName;
        if (!ownerWrapper.empty()) j["wrapper_name"] = ownerWrapper;
        j["string_data"] = col.mStringData.GetName() ? col.mStringData.GetName() : "NoData";
        j["num_sub_object"] = col.GetNumSubObject();
        j["static"] = col.GetStaticAttribute();
        j["default_area"] = col.GetDefaultArea();
        j["can_spin"] = col.GetCanSpin();
        j["can_roll"] = col.GetCanRoll();
        j["can_slide"] = col.GetCanSlide();
        j["can_bounce"] = col.GetCanBounce();

        auto& owners = col.GetOwnerList();
        if (owners.GetSize() > 0)
        {
            JsonValue ownersArr = JsonValue::MakeArray();
            for (int i = 0; i < owners.GetSize(); ++i)
            {
                JsonValue namesArr = JsonValue::MakeArray();
                for (int k = 0; k < owners[i]->mNames.GetSize(); ++k)
                {
                    namesArr.Push(owners[i]->mNames[k] ? owners[i]->mNames[k] : "");
                }
                ownersArr.Push(namesArr);
            }
            j["owners"] = ownersArr;
        }

        auto& selfCols = col.GetSelfCollisionList();
        if (selfCols.GetSize() > 0)
        {
            JsonValue scArr = JsonValue::MakeArray();
            for (int i = 0; i < selfCols.GetSize(); ++i)
            {
                JsonValue sc = JsonValue::MakeObject();
                sc["joint1"] = selfCols[i]->mJointIndex1;
                sc["joint2"] = selfCols[i]->mJointIndex2;
                sc["self1"] = selfCols[i]->mSelfOnly1 != 0;
                sc["self2"] = selfCols[i]->mSelfOnly2 != 0;
                scArr.Push(sc);
            }
            j["self_collisions"] = scArr;
        }

        if (!instances.empty())
        {
            JsonValue instArr = JsonValue::MakeArray();
            for (const auto& m : instances) instArr.Push(MatrixToJson(m));
            j["instances"] = instArr;
        }
        if (col.GetCollisionVolume())
        {
            j["volume"] = SerializeCollisionVolume(col.GetCollisionVolume());
        }
        collisions.Push(j);
    }

    JsonValue UnpackSplineChunk(tlWBSplineChunk* sc)
    {
        JsonValue j = JsonValue::MakeObject();
        j["name"] = sc->GetName() ? sc->GetName() : "";
        JsonValue cvs = JsonValue::MakeArray();
        tlPoint* pts = sc->GetCVs();
        for (unsigned long i = 0; i < sc->GetNumCVs(); ++i) cvs.Push(PointToJson(pts[i]));
        j["cvs"] = cvs;

        for (int i = 0; i < sc->SubChunkCount(); ++i)
        {
            if (sc->GetSubChunk(i)->ID() == SRR2::ChunkID::RAIL)
            {
                auto* rc = dynamic_cast<tlWBRailCamChunk*>(sc->GetSubChunk(i));
                if (rc)
                {
                    JsonValue r = JsonValue::MakeObject();
                    r["name"] = rc->GetName() ? rc->GetName() : "";
                    r["behaviour"] = rc->GetBehaviour();
                    r["min_radius"] = rc->GetMinRadius();
                    r["max_radius"] = rc->GetMaxRadius();
                    r["track_rail"] = rc->GetTrackRail();
                    r["track_dist"] = rc->GetTrackDist();
                    r["reverse_sense"] = rc->GetReverseSense();
                    r["fov"] = rc->GetFOV();
                    r["target_offset"] = PointToJson(rc->GetTargetOffset());
                    r["axis_play"] = PointToJson(rc->GetAxisPlay());
                    r["position_lag"] = rc->GetPositionLag();
                    r["target_lag"] = rc->GetTargetLag();
                    j["rail_cam"] = r;
                }
            }
        }
        return j;
    }

    void UnpackLocator(tlDataChunk* ch)
    {
        auto* lc = dynamic_cast<tlWBLocatorChunk*>(ch);
        if (!lc) return;
        JsonValue j = JsonValue::MakeObject();
        j["name"] = lc->GetName() ? lc->GetName() : "";
        j["locator_type"] = lc->GetType();
        j["position"] = PointToJson(lc->GetPosition());

        JsonValue dataArr = JsonValue::MakeArray();
        unsigned long* elems = lc->GetDataElements();
        for (unsigned long i = 0; i < lc->GetNumDataElements(); ++i) dataArr.Push(elems[i]);
        j["data_elements"] = dataArr;

        JsonValue triggers = JsonValue::MakeArray();
        JsonValue locSplines = JsonValue::MakeArray();

        for (int i = 0; i < lc->SubChunkCount(); ++i)
        {
            tlDataChunk* sub = lc->GetSubChunk(i);
            if (sub->ID() == SRR2::ChunkID::TRIGGER_VOLUME)
            {
                auto* tv = dynamic_cast<tlWBTriggerVolumeChunk*>(sub);
                if (tv)
                {
                    JsonValue tj = JsonValue::MakeObject();
                    tj["name"] = tv->GetName() ? tv->GetName() : "";
                    tj["trigger_type"] = tv->GetType();
                    tj["scale"] = PointToJson(tv->GetScale());
                    tj["matrix"] = MatrixToJson(tv->GetMatrix());
                    triggers.Push(tj);
                }
            }
            else if (sub->ID() == SRR2::ChunkID::SPLINE)
            {
                auto* sc = dynamic_cast<tlWBSplineChunk*>(sub);
                if (sc) locSplines.Push(UnpackSplineChunk(sc));
            }
            else if (sub->ID() == SRR2::ChunkID::EXTRA_MATRIX)
            {
                auto* em = dynamic_cast<tlExtraMatrixChunk*>(sub);
                if (em) j["extra_matrix"] = MatrixToJson(em->GetMatrix());
            }
        }

        if (!triggers.arr.empty()) j["triggers"] = triggers;
        if (!locSplines.arr.empty()) j["splines"] = locSplines;
        locators.Push(j);
    }

    void UnpackIntersection(tlDataChunk* ch)
    {
        auto* ic = dynamic_cast<tlIntersectionChunk*>(ch);
        if (!ic) return;
        JsonValue j = JsonValue::MakeObject();
        j["name"] = ic->GetName() ? ic->GetName() : "";
        j["centre"] = PointToJson(ic->GetCentre());
        j["radius"] = ic->GetRadius();
        j["intersection_type"] = ic->GetType();
        intersections.Push(j);
    }

    void UnpackRoadSegmentData(tlDataChunk* ch)
    {
        auto* dc = dynamic_cast<tlRoadSegmentDataChunk*>(ch);
        if (!dc) return;
        JsonValue j = JsonValue::MakeObject();
        j["name"] = dc->GetName() ? dc->GetName() : "";
        j["segment_type"] = dc->GetType();
        j["num_lanes"] = dc->GetNumLanes();
        j["has_shoulder"] = dc->GetHasShoulder();
        j["direction"] = PointToJson(dc->GetDirection());
        j["top"] = PointToJson(dc->GetTop());
        j["bottom"] = PointToJson(dc->GetBottom());
        roadSegDatas.Push(j);
    }

    void UnpackRoad(tlDataChunk* ch)
    {
        auto* rc = dynamic_cast<tlRoadChunk*>(ch);
        if (!rc) return;
        JsonValue j = JsonValue::MakeObject();
        j["name"] = rc->GetName() ? rc->GetName() : "";
        j["road_type"] = rc->GetType();
        j["start_intersection"] = rc->GetStartIntersection() ? rc->GetStartIntersection() : "";
        j["end_intersection"] = rc->GetEndIntersection() ? rc->GetEndIntersection() : "";
        j["density"] = rc->GetDensity();
        j["speed"] = rc->GetSpeed();

        JsonValue segs = JsonValue::MakeArray();
        for (int i = 0; i < rc->SubChunkCount(); ++i)
        {
            if (rc->GetSubChunk(i)->ID() == SRR2::ChunkID::ROAD_SEGMENT)
            {
                auto* sc = dynamic_cast<tlRoadSegmentChunk*>(rc->GetSubChunk(i));
                if (sc)
                {
                    JsonValue sj = JsonValue::MakeObject();
                    sj["name"] = sc->GetName() ? sc->GetName() : "";
                    sj["data_name"] = sc->GetRoadSegmentData() ? sc->GetRoadSegmentData() : "";
                    sj["hierarchy_matrix"] = MatrixToJson(sc->GetHierarchyMatrix());
                    sj["scale_matrix"] = MatrixToJson(sc->GetScaleMatrix());
                    segs.Push(sj);
                }
            }
        }
        j["segments"] = segs;
        roads.Push(j);
    }

    void UnpackFence(tlDataChunk* ch, const std::string& fenceKind)
    {
        for (int i = 0; i < ch->SubChunkCount(); ++i)
        {
            tlDataChunk* sub = ch->GetSubChunk(i);
            if (sub->ID() == SRR2::ChunkID::WALL)
            {
                auto* wc = dynamic_cast<tlWallChunk*>(sub);
                if (wc)
                {
                    JsonValue j = JsonValue::MakeObject();
                    j["kind"] = fenceKind;
                    j["start"] = PointToJson(wc->GetStart());
                    j["end"] = PointToJson(wc->GetEnd());
                    j["normal"] = PointToJson(wc->GetNormal());
                    fences.Push(j);
                }
            }
        }
    }

    void UnpackPedpath(tlDataChunk* ch)
    {
        auto* pc = dynamic_cast<tlPedpathChunk*>(ch);
        if (!pc) return;
        JsonValue pts = JsonValue::MakeArray();
        tlPoint* arr = pc->GetPoints();
        for (unsigned long i = 0; i < pc->GetNumPoints(); ++i) pts.Push(PointToJson(arr[i]));
        JsonValue j = JsonValue::MakeObject();
        j["points"] = pts;
        pedpaths.Push(j);
    }

    void UnpackDSGWrapper(tlDataChunk* wrapper, const std::string& dsgType)
    {
        std::string wName = wrapper->GetName() ? wrapper->GetName() : "";
        unsigned long hasAlpha = 0;
        if (auto* ed = dynamic_cast<tlEntityDSGChunk*>(wrapper)) hasAlpha = ed->GetHasAlpha();
        else if (auto* ied = dynamic_cast<tlInstaEntityDSGChunk*>(wrapper)) hasAlpha = ied->GetHasAlpha();

        // First collect any instance matrices from tlInstancesChunk inside this DSG wrapper
        std::vector<tlMatrix> instances;
        for (int i = 0; i < wrapper->SubChunkCount(); ++i)
        {
            tlDataChunk* sub = wrapper->GetSubChunk(i);
            if (sub->ID() == SRR2::ChunkID::INSTANCES)
            {
                tlMatrix id;
                id.IdentityMatrix();
                CollectScenegraphTransforms(sub, id, instances);
            }
        }

        // Now extract meshes, textures, shaders, collisions inside wrapper
        for (int i = 0; i < wrapper->SubChunkCount(); ++i)
        {
            tlDataChunk* sub = wrapper->GetSubChunk(i);
            switch (sub->ID())
            {
                case Pure3D::Texture::TEXTURE:
                    UnpackTexture(sub);
                    break;
                case Pure3D::Shader::SHADER:
                    UnpackShader(sub);
                    break;
                case Pure3D::Mesh::MESH:
                    UnpackMesh(sub, dsgType, wName, hasAlpha, instances);
                    break;
                case Simulation::Collision::OBJECT:
                    UnpackCollision(sub, dsgType, wName, instances);
                    break;
                default:
                    // Recurse into nested wrappers (e.g., ANIM_DSG_WRAPPER, WORLD_SPHERE_DSG)
                    if (sub->ID() == SRR2::ChunkID::ENTITY_DSG ||
                        sub->ID() == SRR2::ChunkID::STATIC_PHYS_DSG ||
                        sub->ID() == SRR2::ChunkID::DYNA_PHYS_DSG ||
                        sub->ID() == SRR2::ChunkID::INSTA_ENTITY_DSG ||
                        sub->ID() == SRR2::ChunkID::INSTA_STATIC_PHYS_DSG ||
                        sub->ID() == SRR2::ChunkID::ANIM_DSG_WRAPPER ||
                        sub->ID() == SRR2::ChunkID::ANIM_OBJ_DSG_WRAPPER)
                    {
                        UnpackDSGWrapper(sub, dsgType);
                    }
                    break;
            }
        }
    }

    void CollectSkeletonsPass(tlDataChunk* parent)
    {
        for (int i = 0; i < parent->SubChunkCount(); ++i)
        {
            tlDataChunk* ch = parent->GetSubChunk(i);
            if (ch->ID() == P3D_SKELETON)
            {
                tlSkeleton skel(ch);
                std::string sname = skel.GetName() ? skel.GetName() : "";
                int n = skel.GetNumJoints();
                std::vector<tlMatrix> worlds(n);
                std::vector<std::string> jnames(n);
                JsonValue jArr = JsonValue::MakeArray();
                for (int j = 0; j < n; ++j)
                {
                    tlSkeletonJoint* joint = skel.GetJoint(j);
                    int p = joint->GetParent();
                    tlMatrix local = joint->GetRestPose();
                    if (p >= 0 && p < j)
                        worlds[j] = local * worlds[p];
                    else
                        worlds[j] = local;
                    jnames[j] = joint->GetName() ? joint->GetName() : "";

                    JsonValue jj = JsonValue::MakeObject();
                    jj["index"] = j;
                    jj["name"] = jnames[j];
                    jj["parent"] = p;
                    jj["local_matrix"] = MatrixToJson(local);
                    jj["world_matrix"] = MatrixToJson(worlds[j]);
                    jArr.Push(jj);
                }
                if (!sname.empty() && !skeletonJointWorlds.count(sname))
                {
                    skeletonJointWorlds[sname] = worlds;
                    skeletonJointNames[sname] = jnames;
                    JsonValue sj = JsonValue::MakeObject();
                    sj["name"] = sname;
                    sj["joints"] = jArr;
                    skeletons.Push(sj);
                }
            }
            else if (ch->SubChunkCount() > 0 &&
                     (ch->ID() == SRR2::ChunkID::ANIM_DSG ||
                      ch->ID() == SRR2::ChunkID::ANIM_COLL_DSG ||
                      ch->ID() == SRR2::ChunkID::DYNA_PHYS_DSG ||
                      ch->ID() == SRR2::ChunkID::INSTA_ANIM_DYNA_PHYS_DSG ||
                      ch->ID() == SRR2::ChunkID::ANIM_DSG_WRAPPER ||
                      ch->ID() == SRR2::ChunkID::ANIM_OBJ_DSG_WRAPPER ||
                      ch->ID() == SRR2::ChunkID::WORLD_SPHERE_DSG ||
                      ch->ID() == SRR2::ChunkID::BREAKABLE_OBJECT))
            {
                CollectSkeletonsPass(ch);
            }
        }
    }

    void CollectCompositesPass(tlDataChunk* parent)
    {
        for (int i = 0; i < parent->SubChunkCount(); ++i)
        {
            tlDataChunk* ch = parent->GetSubChunk(i);
            if (ch->ID() == P3D_COMPOSITE_DRAWABLE)
            {
                tlCompositeDrawable comp(ch);
                std::string skelName = comp.GetSkeletonName() ? comp.GetSkeletonName() : "";
                auto sit = skeletonJointWorlds.find(skelName);
                if (sit != skeletonJointWorlds.end())
                {
                    const auto& worlds = sit->second;
                    auto props = comp.GetSubProps();
                    for (int p = 0; p < props.Count(); ++p)
                    {
                        tlCompositeDrawableProp* prop = props[p];
                        if (!prop || !prop->GetName()) continue;
                        int jid = prop->GetSkeletonJointID();
                        if (jid >= 0 && jid < static_cast<int>(worlds.size()))
                        {
                            compositePropInstances[prop->GetName()].push_back(worlds[jid]);
                        }
                    }
                }
            }
            else if (ch->SubChunkCount() > 0 &&
                     (ch->ID() == SRR2::ChunkID::ANIM_DSG ||
                      ch->ID() == SRR2::ChunkID::ANIM_COLL_DSG ||
                      ch->ID() == SRR2::ChunkID::DYNA_PHYS_DSG ||
                      ch->ID() == SRR2::ChunkID::INSTA_ANIM_DYNA_PHYS_DSG ||
                      ch->ID() == SRR2::ChunkID::ANIM_DSG_WRAPPER ||
                      ch->ID() == SRR2::ChunkID::ANIM_OBJ_DSG_WRAPPER ||
                      ch->ID() == SRR2::ChunkID::WORLD_SPHERE_DSG ||
                      ch->ID() == SRR2::ChunkID::BREAKABLE_OBJECT))
            {
                CollectCompositesPass(ch);
            }
        }
    }

    void WalkRoot(tlDataChunk* root)
    {
        CollectSkeletonsPass(root);
        CollectCompositesPass(root);

        int intersectCounter = 0;
        for (int i = 0; i < root->SubChunkCount(); ++i)
        {
            tlDataChunk* ch = root->GetSubChunk(i);
            switch (ch->ID())
            {
                case Pure3D::Texture::TEXTURE:
                    UnpackTexture(ch);
                    break;
                case Pure3D::Shader::SHADER:
                    UnpackShader(ch);
                    break;
                case Pure3D::Mesh::MESH:
                    UnpackMesh(ch, "mesh", "", 0, {});
                    break;
                case Simulation::Collision::OBJECT:
                    UnpackCollision(ch);
                    break;
                case SRR2::ChunkID::ENTITY_DSG:
                    UnpackDSGWrapper(ch, "entity_dsg");
                    break;
                case SRR2::ChunkID::STATIC_PHYS_DSG:
                    UnpackDSGWrapper(ch, "static_phys_dsg");
                    break;
                case SRR2::ChunkID::DYNA_PHYS_DSG:
                    UnpackDSGWrapper(ch, "dyna_phys_dsg");
                    break;
                case SRR2::ChunkID::INSTA_ENTITY_DSG:
                    UnpackDSGWrapper(ch, "insta_entity_dsg");
                    break;
                case SRR2::ChunkID::INSTA_STATIC_PHYS_DSG:
                    UnpackDSGWrapper(ch, "insta_static_phys_dsg");
                    break;
                case SRR2::ChunkID::WORLD_SPHERE_DSG:
                    UnpackDSGWrapper(ch, "world_sphere_dsg");
                    break;
                case SRR2::ChunkID::ANIM_COLL_DSG:
                    UnpackDSGWrapper(ch, "anim_coll_dsg");
                    break;
                case SRR2::ChunkID::ANIM_DSG:
                    UnpackDSGWrapper(ch, "anim_dsg");
                    break;
                case SRR2::ChunkID::INSTA_ANIM_DYNA_PHYS_DSG:
                    UnpackDSGWrapper(ch, "insta_anim_dyna_phys_dsg");
                    break;
                case SRR2::ChunkID::BREAKABLE_OBJECT:
                    UnpackDSGWrapper(ch, "breakable_object");
                    break;
                case SRR2::ChunkID::CHUNK_SET:
                    UnpackDSGWrapper(ch, "chunk_set");
                    break;
                case SRR2::ChunkID::INTERSECT_DSG:
                    UnpackIntersectDSG(ch, intersectCounter++);
                    break;
                case SRR2::ChunkID::LOCATOR:
                    UnpackLocator(ch);
                    break;
                case SRR2::ChunkID::SPLINE:
                {
                    auto* sc = dynamic_cast<tlWBSplineChunk*>(ch);
                    if (sc) splines.Push(UnpackSplineChunk(sc));
                    break;
                }
                case SRR2::ChunkID::INTERSECTION:
                    UnpackIntersection(ch);
                    break;
                case SRR2::ChunkID::ROAD_SEGMENT_DATA:
                    UnpackRoadSegmentData(ch);
                    break;
                case SRR2::ChunkID::ROAD:
                    UnpackRoad(ch);
                    break;
                case SRR2::ChunkID::FENCELINE:
                    UnpackFence(ch, "fenceline");
                    break;
                case SRR2::ChunkID::FENCE_DSG:
                    UnpackFence(ch, "fence_dsg");
                    break;
                case SRR2::ChunkID::WALL:
                {
                    auto* wc = dynamic_cast<tlWallChunk*>(ch);
                    if (wc)
                    {
                        JsonValue j = JsonValue::MakeObject();
                        j["kind"] = "wall";
                        j["start"] = PointToJson(wc->GetStart());
                        j["end"] = PointToJson(wc->GetEnd());
                        j["normal"] = PointToJson(wc->GetNormal());
                        fences.Push(j);
                    }
                    break;
                }
                case SRR2::ChunkID::PED_PATH:
                    UnpackPedpath(ch);
                    break;
                default:
                    break;
            }
        }
    }
};

static int CmdUnpack(const std::string& inputPath, const std::string& outDir, bool extractTextures)
{
    tlFile input(new tlFileByteStream(inputPath.c_str(), omREAD), tlFile::FROMFILE);
    if (!input.IsOpen())
    {
        std::fprintf(stderr, "Error: could not open %s\n", inputPath.c_str());
        return 1;
    }

    tlDataChunk* root = new tlDataChunk(&input);
    input.Close();

    EnsureDir(outDir);
    UnpackContext ctx;
    ctx.outDir = outDir;
    ctx.texDir = JoinPath(outDir, "textures");
    ctx.extractTextures = extractTextures;
    if (extractTextures) EnsureDir(ctx.texDir);

    ctx.WalkRoot(root);

    std::string binPath = JoinPath(outDir, "geometry.bin");
    ctx.bin.Save(binPath);

    JsonValue scene = JsonValue::MakeObject();
    scene["version"] = 1;
    scene["source_p3d"] = inputPath;
    scene["geometry_bin"] = "geometry.bin";
    scene["textures"] = ctx.textures;
    scene["shaders"] = ctx.shaders;
    scene["meshes"] = ctx.meshes;
    scene["collisions"] = ctx.collisions;
    scene["locators"] = ctx.locators;
    scene["splines"] = ctx.splines;
    scene["intersections"] = ctx.intersections;
    scene["road_segment_data"] = ctx.roadSegDatas;
    scene["roads"] = ctx.roads;
    scene["fences"] = ctx.fences;
    scene["pedpaths"] = ctx.pedpaths;
    scene["skeletons"] = ctx.skeletons;

    WriteTextFile(JoinPath(outDir, "scene.json"), scene.Dump(2));

    std::printf("Unpacked %s -> %s (textures:%zu shaders:%zu meshes:%zu collisions:%zu locators:%zu roads:%zu intersections:%zu fences:%zu pedpaths:%zu)\n",
        inputPath.c_str(), outDir.c_str(),
        ctx.textures.arr.size(), ctx.shaders.arr.size(), ctx.meshes.arr.size(),
        ctx.collisions.arr.size(), ctx.locators.arr.size(), ctx.roads.arr.size(),
        ctx.intersections.arr.size(), ctx.fences.arr.size(), ctx.pedpaths.arr.size());

    delete root;
    return 0;
}

//-----------------------------------------------------------------------------
// PACK command
//-----------------------------------------------------------------------------

static tlDataChunk* BuildTextureChunk(const JsonValue& j, const std::string& inDir)
{
    std::string name = j.Get("name") ? j.Get("name")->AsString() : "";
    std::string pngRel = j.Get("png") ? j.Get("png")->AsString() : "";
    if (name.empty() || pngRel.empty()) return nullptr;

    std::string pngPath = pngRel;
    if (pngPath.size() < 2 || (pngPath[1] != ':' && pngPath[0] != '\\' && pngPath[0] != '/'))
    {
        pngPath = JoinPath(inDir, pngRel);
    }

    tlImage img;
    if (!img.Load(pngPath.c_str()))
    {
        std::fprintf(stderr, "Warning: failed to load texture image %s\n", pngPath.c_str());
        return nullptr;
    }

    img.SetName(name.c_str());
    std::string fmtStr = j.Get("format") ? j.Get("format")->AsString("PNG") : "PNG";
    tlImageFormat targetFmt = StrToImageFormat(fmtStr);
    bool wantAlpha = img.HasAlpha() || (j.Get("has_alpha") && j.Get("has_alpha")->AsBool());
    img.Convert(32, false, wantAlpha);
    img.SetFormat(targetFmt);

    tlTexture tex;
    tex.SetName(name.c_str());
    tex.SetSize(img.GetWidth(), img.GetHeight());
    tex.SetBpp(img.GetBpp());
    tex.SetAlphaDepth(wantAlpha ? (targetFmt == IMG_DXT1 ? 1 : 8) : 0);
    tex.SetTextureType(ImageFmtToTexType(targetFmt, false));
    tex.AddImage(img);

    return tex.Chunk();
}

static tlDataChunk* BuildShaderChunk(const JsonValue& j)
{
    auto* sc = new tlShaderChunk();
    sc->SetName(j.Get("name") ? j.Get("name")->AsString().c_str() : "default_shader");
    sc->SetVersion(0);
    sc->SetPddiShaderName(j.Get("pddi_shader") ? j.Get("pddi_shader")->AsString("simple").c_str() : "simple");
    sc->SetHasTranslucency((j.Get("translucent") && j.Get("translucent")->AsBool()) ? 1 : 0);
    sc->SetVertexNeeds(j.Get("vertex_needs") ? j.Get("vertex_needs")->AsULong(0) : 0);
    sc->SetVertexMask(j.Get("vertex_mask") ? j.Get("vertex_mask")->AsULong(0xffffffff) : 0xffffffff);

    unsigned long paramCount = 0;

    if (const JsonValue* tp = j.Get("tex_params"))
    {
        for (const auto& kv : tp->obj)
        {
            auto* p = new tlShaderTextureParamChunk();
            p->SetParam(StrToFourCC(kv.first));
            p->SetValue(kv.second.AsString().c_str());
            sc->AppendSubChunk(p);
            paramCount++;
        }
    }
    if (const JsonValue* ip = j.Get("int_params"))
    {
        for (const auto& kv : ip->obj)
        {
            auto* p = new tlShaderIntParamChunk();
            p->SetParam(StrToFourCC(kv.first));
            p->SetValue(kv.second.AsULong());
            sc->AppendSubChunk(p);
            paramCount++;
        }
    }
    if (const JsonValue* fp = j.Get("float_params"))
    {
        for (const auto& kv : fp->obj)
        {
            auto* p = new tlShaderFloatParamChunk();
            p->SetParam(StrToFourCC(kv.first));
            p->SetValue(kv.second.AsFloat());
            sc->AppendSubChunk(p);
            paramCount++;
        }
    }
    if (const JsonValue* cp = j.Get("colour_params"))
    {
        for (const auto& kv : cp->obj)
        {
            if (kv.second.type == JsonValue::Array && kv.second.arr.size() >= 4)
            {
                tlColour c(
                    kv.second.arr[0].AsFloat(1.0f),
                    kv.second.arr[1].AsFloat(1.0f),
                    kv.second.arr[2].AsFloat(1.0f),
                    kv.second.arr[3].AsFloat(1.0f)
                );
                auto* p = new tlShaderColourParamChunk();
                p->SetParam(StrToFourCC(kv.first));
                p->SetValue(c.ULong());
                sc->AppendSubChunk(p);
                paramCount++;
            }
        }
    }
    if (const JsonValue* vp = j.Get("vector_params"))
    {
        for (const auto& kv : vp->obj)
        {
            auto* p = new tlShaderVectorParamChunk();
            p->SetParam(StrToFourCC(kv.first));
            p->SetValue(JsonToPoint(&kv.second));
            sc->AppendSubChunk(p);
            paramCount++;
        }
    }

    sc->SetNumParams(paramCount);
    return sc;
}

static tlDataChunk* BuildMeshChunk(const JsonValue& j, const std::vector<unsigned char>& bin)
{
    std::string dsgType = j.Get("dsg_type") ? j.Get("dsg_type")->AsString("mesh") : "mesh";
    std::string name = j.Get("name") ? j.Get("name")->AsString("mesh") : "mesh";
    const JsonValue* pgs = j.Get("primgroups");
    if (!pgs || pgs->type != JsonValue::Array || pgs->arr.empty()) return nullptr;

    if (dsgType == "intersect_dsg")
    {
        const JsonValue& pgj = pgs->arr[0];
        int vCount = pgj.Get("vertex_count") ? pgj.Get("vertex_count")->AsInt(0) : 0;
        int tCount = pgj.Get("tri_count") ? pgj.Get("tri_count")->AsInt(0) : 0;
        size_t posOff = pgj.Get("pos_offset") ? static_cast<size_t>(pgj.Get("pos_offset")->AsULong()) : 0;
        size_t idxOff = pgj.Get("idx_offset") ? static_cast<size_t>(pgj.Get("idx_offset")->AsULong()) : 0;
        if (vCount <= 0 || tCount <= 0) return nullptr;
        if (posOff + static_cast<size_t>(vCount) * 3 * sizeof(float) > bin.size()) return nullptr;
        if (idxOff + static_cast<size_t>(tCount) * 3 * sizeof(unsigned int) > bin.size()) return nullptr;

        const float* posPtr = reinterpret_cast<const float*>(bin.data() + posOff);
        const unsigned int* idxPtr = reinterpret_cast<const unsigned int*>(bin.data() + idxOff);

        std::vector<tlPoint> pts(vCount);
        tlPoint bmin(1e30f, 1e30f, 1e30f), bmax(-1e30f, -1e30f, -1e30f);
        for (int i = 0; i < vCount; ++i)
        {
            pts[i] = tlPoint(posPtr[i * 3 + 0], posPtr[i * 3 + 1], posPtr[i * 3 + 2]);
            bmin.x = std::min(bmin.x, pts[i].x); bmin.y = std::min(bmin.y, pts[i].y); bmin.z = std::min(bmin.z, pts[i].z);
            bmax.x = std::max(bmax.x, pts[i].x); bmax.y = std::max(bmax.y, pts[i].y); bmax.z = std::max(bmax.z, pts[i].z);
        }

        std::vector<unsigned long> inds(static_cast<size_t>(tCount) * 3);
        std::vector<tlPoint> faceNormals(tCount);
        for (int t = 0; t < tCount; ++t)
        {
            unsigned int i0 = idxPtr[t * 3 + 0];
            unsigned int i1 = idxPtr[t * 3 + 1];
            unsigned int i2 = idxPtr[t * 3 + 2];
            inds[t * 3 + 0] = i0;
            inds[t * 3 + 1] = i1;
            inds[t * 3 + 2] = i2;
            tlPoint e1 = pts[i1] - pts[i0];
            tlPoint e2 = pts[i2] - pts[i0];
            tlPoint n = CrossProd(e1, e2);
            float len = Length(n);
            if (len > 1e-6f) n /= len;
            else n = tlPoint(0, 1, 0);
            faceNormals[t] = n;
        }

        auto* ic = new tlIntersectDSGChunk();
        ic->SetNumIndices(static_cast<unsigned long>(inds.size()));
        ic->SetIndices(inds.data(), static_cast<int>(inds.size()));
        ic->SetNumPositions(static_cast<unsigned long>(pts.size()));
        ic->SetPositions(pts.data(), static_cast<int>(pts.size()));
        ic->SetNumNormals(static_cast<unsigned long>(faceNormals.size()));
        ic->SetNormals(faceNormals.data(), static_cast<int>(faceNormals.size()));

        auto* bbox = new tlBBoxChunk();
        bbox->SetBox(tlBox(bmin, bmax));
        ic->AppendSubChunk(bbox);

        tlPoint center = (bmin + bmax) * 0.5f;
        float radius = Length(bmax - center);
        auto* bsph = new tlBSphereChunk();
        bsph->SetSphere(tlSphere(rmt::Sphere(center, radius)));
        ic->AppendSubChunk(bsph);

        return ic;
    }

    tlPrimGroupMesh mesh;
    mesh.SetName(name.c_str());
    mesh.SetCastShadow(j.Get("cast_shadow") ? j.Get("cast_shadow")->AsBool(false) : false);

    for (const auto& pgj : pgs->arr)
    {
        int vCount = pgj.Get("vertex_count") ? pgj.Get("vertex_count")->AsInt(0) : 0;
        int tCount = pgj.Get("tri_count") ? pgj.Get("tri_count")->AsInt(0) : 0;
        if (vCount <= 0 || tCount <= 0) continue;

        size_t posOff = pgj.Get("pos_offset") ? static_cast<size_t>(pgj.Get("pos_offset")->AsULong()) : 0;
        size_t idxOff = pgj.Get("idx_offset") ? static_cast<size_t>(pgj.Get("idx_offset")->AsULong()) : 0;
        if (posOff + static_cast<size_t>(vCount) * 3 * sizeof(float) > bin.size()) continue;
        if (idxOff + static_cast<size_t>(tCount) * 3 * sizeof(unsigned int) > bin.size()) continue;

        const float* posPtr = reinterpret_cast<const float*>(bin.data() + posOff);
        const unsigned int* idxPtr = reinterpret_cast<const unsigned int*>(bin.data() + idxOff);

        const float* normPtr = nullptr;
        if (const JsonValue* no = pgj.Get("norm_offset"))
        {
            size_t off = static_cast<size_t>(no->AsULong());
            if (off + static_cast<size_t>(vCount) * 3 * sizeof(float) <= bin.size())
                normPtr = reinterpret_cast<const float*>(bin.data() + off);
        }
        const float* colPtr = nullptr;
        if (const JsonValue* co = pgj.Get("col_offset"))
        {
            size_t off = static_cast<size_t>(co->AsULong());
            if (off + static_cast<size_t>(vCount) * 4 * sizeof(float) <= bin.size())
                colPtr = reinterpret_cast<const float*>(bin.data() + off);
        }
        const float* uv0Ptr = nullptr;
        if (const JsonValue* u0 = pgj.Get("uv0_offset"))
        {
            size_t off = static_cast<size_t>(u0->AsULong());
            if (off + static_cast<size_t>(vCount) * 2 * sizeof(float) <= bin.size())
                uv0Ptr = reinterpret_cast<const float*>(bin.data() + off);
        }
        const float* uv1Ptr = nullptr;
        if (const JsonValue* u1 = pgj.Get("uv1_offset"))
        {
            size_t off = static_cast<size_t>(u1->AsULong());
            if (off + static_cast<size_t>(vCount) * 2 * sizeof(float) <= bin.size())
                uv1Ptr = reinterpret_cast<const float*>(bin.data() + off);
        }

        unsigned long vType = PDDI_V_POSITION;
        if (normPtr) vType |= PDDI_V_NORMAL;
        if (colPtr)  vType |= PDDI_V_COLOUR;
        if (uv1Ptr)      vType |= PDDI_V_UVCOUNT2;
        else if (uv0Ptr) vType |= PDDI_V_UVCOUNT1;

        auto* pg = new tlPrimGroup();
        pg->SetType(PDDI_PRIM_TRIANGLES);
        pg->SetVertexType(vType);
        pg->SetShader(pgj.Get("shader") ? pgj.Get("shader")->AsString().c_str() : "");
        pg->SetVertexCount(vCount);

        for (int v = 0; v < vCount; ++v)
        {
            tlVertex* vert = new tlVertex();
            vert->SetVertexFormat(vType);
            vert->SetCoord(tlPoint(posPtr[v * 3 + 0], posPtr[v * 3 + 1], posPtr[v * 3 + 2]));
            if (normPtr) vert->SetNormal(tlPoint(normPtr[v * 3 + 0], normPtr[v * 3 + 1], normPtr[v * 3 + 2]));
            if (colPtr)  vert->SetColour(tlColour(colPtr[v * 4 + 0], colPtr[v * 4 + 1], colPtr[v * 4 + 2], colPtr[v * 4 + 3]), 0);
            if (uv0Ptr)  vert->SetUV(0, tlUV(uv0Ptr[v * 2 + 0], uv0Ptr[v * 2 + 1]));
            if (uv1Ptr)  vert->SetUV(1, tlUV(uv1Ptr[v * 2 + 0], uv1Ptr[v * 2 + 1]));
            pg->SetVertex(v, vert);
        }

        tlTable<unsigned long int> indices;
        indices.SetCount(tCount * 3);
        for (int k = 0; k < tCount * 3; ++k)
        {
            indices[k] = static_cast<unsigned long int>(idxPtr[k]);
        }
        pg->SetIndexList(indices);
        mesh.AddPrimGroup(pg);
    }

    if (mesh.NumPrimGroups() == 0) return nullptr;
    mesh.UpdateBounds();
    tlDataChunk* meshChunk = mesh.Chunk();

    if (dsgType == "entity_dsg")
    {
        auto* ed = new tlEntityDSGChunk();
        std::string wName = j.Get("wrapper_name") ? j.Get("wrapper_name")->AsString(name) : name;
        ed->SetName(wName.c_str());
        ed->SetVersion(0);
        ed->SetHasAlpha((j.Get("has_alpha") && j.Get("has_alpha")->AsBool()) ? 1 : 0);
        ed->AppendSubChunk(meshChunk);
        return ed;
    }

    return meshChunk;
}

static tlDataChunk* BuildCollisionObjectOnly(const JsonValue& j)
{
    tlCollisionObject col;
    col.SetName(j.Get("name") ? j.Get("name")->AsString("collision").c_str() : "collision");
    if (const JsonValue* sd = j.Get("string_data")) col.mStringData.SetName(sd->AsString("NoData").c_str());
    if (const JsonValue* ns = j.Get("num_sub_object")) col.SetNumSubObject(ns->AsInt(0));
    col.SetStaticAttribute(j.Get("static") ? j.Get("static")->AsBool(true) : true);
    col.SetDefaultArea(j.Get("default_area") ? static_cast<unsigned int>(j.Get("default_area")->AsULong(0)) : 0);
    col.SetCanSpin(j.Get("can_spin") ? j.Get("can_spin")->AsBool(true) : true);
    col.SetCanRoll(j.Get("can_roll") ? j.Get("can_roll")->AsBool(true) : true);
    col.SetCanSlide(j.Get("can_slide") ? j.Get("can_slide")->AsBool(true) : true);
    col.SetCanBounce(j.Get("can_bounce") ? j.Get("can_bounce")->AsBool(true) : true);

    if (const JsonValue* owners = j.Get("owners"))
    {
        if (!owners->arr.empty())
        {
            col.SetNumOwner(static_cast<int>(owners->arr.size()));
            for (size_t i = 0; i < owners->arr.size(); ++i)
            {
                for (const auto& nm : owners->arr[i].arr)
                {
                    col.AddOwnerName(static_cast<int>(i), nm.AsString().c_str());
                }
            }
        }
    }

    if (const JsonValue* scs = j.Get("self_collisions"))
    {
        for (const auto& sc : scs->arr)
        {
            int j1 = sc.Get("joint1") ? sc.Get("joint1")->AsInt(0) : 0;
            int j2 = sc.Get("joint2") ? sc.Get("joint2")->AsInt(0) : 0;
            bool s1 = sc.Get("self1") ? sc.Get("self1")->AsBool(true) : true;
            bool s2 = sc.Get("self2") ? sc.Get("self2")->AsBool(true) : true;
            col.AddSelfCollision(j1, j2, s1, s2);
        }
    }

    if (const JsonValue* vol = j.Get("volume"))
    {
        col.SetCollisionVolume(DeserializeCollisionVolume(*vol));
    }
    return col.Chunk();
}

static tlDataChunk* BuildCollisionChunk(const JsonValue& j)
{
    tlDataChunk* colChunk = BuildCollisionObjectOnly(j);
    std::string dsgType = j.Get("dsg_type") ? j.Get("dsg_type")->AsString("collision") : "collision";
    if (dsgType == "static_phys_dsg")
    {
        auto* sp = new tlStaticPhysDSGChunk();
        std::string wName = j.Get("wrapper_name") ? j.Get("wrapper_name")->AsString() : "";
        if (wName.empty()) wName = j.Get("name") ? j.Get("name")->AsString("static_phys") : "static_phys";
        sp->SetName(wName.c_str());
        sp->SetVersion(0);
        sp->AppendSubChunk(colChunk);
        auto* oa = new tlObjectAttributeChunk();
        oa->SetClassType(0);
        oa->SetPhyPropID(0);
        oa->SetSound("nosound");
        sp->AppendSubChunk(oa);
        return sp;
    }
    return colChunk;
}

static tlWBSplineChunk* BuildSplineChunk(const JsonValue& j)
{
    auto* sc = new tlWBSplineChunk();
    sc->SetName(j.Get("name") ? j.Get("name")->AsString("spline").c_str() : "spline");
    std::vector<tlPoint> cvs;
    if (const JsonValue* arr = j.Get("cvs"))
    {
        for (const auto& pt : arr->arr) cvs.push_back(JsonToPoint(&pt));
    }
    sc->SetNumCVs(static_cast<unsigned long>(cvs.size()));
    if (!cvs.empty()) sc->SetCVs(cvs.data(), static_cast<int>(cvs.size()));

    if (const JsonValue* rj = j.Get("rail_cam"))
    {
        auto* rc = new tlWBRailCamChunk();
        rc->SetName(rj->Get("name") ? rj->Get("name")->AsString().c_str() : "");
        rc->SetBehaviour(rj->Get("behaviour") ? rj->Get("behaviour")->AsULong(0) : 0);
        rc->SetMinRadius(rj->Get("min_radius") ? rj->Get("min_radius")->AsFloat(0.0f) : 0.0f);
        rc->SetMaxRadius(rj->Get("max_radius") ? rj->Get("max_radius")->AsFloat(1.0f) : 1.0f);
        rc->SetTrackRail(rj->Get("track_rail") ? rj->Get("track_rail")->AsULong(0) : 0);
        rc->SetTrackDist(rj->Get("track_dist") ? rj->Get("track_dist")->AsFloat(0.0f) : 0.0f);
        rc->SetReverseSense(rj->Get("reverse_sense") ? rj->Get("reverse_sense")->AsULong(0) : 0);
        rc->SetFOV(rj->Get("fov") ? rj->Get("fov")->AsFloat(70.0f) : 70.0f);
        rc->SetTargetOffset(JsonToPoint(rj->Get("target_offset")));
        rc->SetAxisPlay(JsonToPoint(rj->Get("axis_play")));
        rc->SetPositionLag(rj->Get("position_lag") ? rj->Get("position_lag")->AsFloat(0.0f) : 0.0f);
        rc->SetTargetLag(rj->Get("target_lag") ? rj->Get("target_lag")->AsFloat(0.0f) : 0.0f);
        sc->AppendSubChunk(rc);
    }
    return sc;
}

static tlDataChunk* BuildLocatorChunk(const JsonValue& j)
{
    auto* lc = new tlWBLocatorChunk();
    lc->SetName(j.Get("name") ? j.Get("name")->AsString("locator").c_str() : "locator");
    lc->SetType(j.Get("locator_type") ? j.Get("locator_type")->AsULong(0) : 0);
    lc->SetPosition(JsonToPoint(j.Get("position")));

    std::vector<unsigned long> elems;
    if (const JsonValue* de = j.Get("data_elements"))
    {
        for (const auto& e : de->arr) elems.push_back(e.AsULong());
    }
    lc->SetNumDataElements(static_cast<unsigned long>(elems.size()));
    if (!elems.empty()) lc->SetDataElements(elems.data(), static_cast<int>(elems.size()));

    unsigned long numTriggers = 0;
    if (const JsonValue* trs = j.Get("triggers"))
    {
        for (const auto& tj : trs->arr)
        {
            auto* tv = new tlWBTriggerVolumeChunk();
            tv->SetName(tj.Get("name") ? tj.Get("name")->AsString("trigger").c_str() : "trigger");
            tv->SetType(tj.Get("trigger_type") ? tj.Get("trigger_type")->AsULong(0) : 0);
            tv->SetScale(JsonToPoint(tj.Get("scale"), tlPoint(1, 1, 1)));
            tv->SetMatrix(JsonToMatrix(tj.Get("matrix")));
            lc->AppendSubChunk(tv);
            numTriggers++;
        }
    }
    lc->SetNumTriggers(numTriggers);

    if (const JsonValue* sps = j.Get("splines"))
    {
        for (const auto& sj : sps->arr) lc->AppendSubChunk(BuildSplineChunk(sj));
    }

    if (const JsonValue* em = j.Get("extra_matrix"))
    {
        auto* emc = new tlExtraMatrixChunk();
        emc->SetMatrix(JsonToMatrix(em));
        lc->AppendSubChunk(emc);
    }

    return lc;
}

static int CmdPack(const std::string& inDir, const std::string& outputPath, const std::string& baseP3d)
{
    JsonValue scene = JsonParser::Parse(ReadTextFile(JoinPath(inDir, "scene.json")));

    std::vector<unsigned char> bin;
    std::string binName = scene.Get("geometry_bin") ? scene.Get("geometry_bin")->AsString("geometry.bin") : "geometry.bin";
    std::string binPath = JoinPath(inDir, binName);
    {
        std::ifstream ifs(binPath, std::ios::binary | std::ios::ate);
        if (ifs)
        {
            std::streamsize sz = ifs.tellg();
            if (sz > 0)
            {
                bin.resize(static_cast<size_t>(sz));
                ifs.seekg(0, std::ios::beg);
                ifs.read(reinterpret_cast<char*>(bin.data()), sz);
            }
        }
    }

    // Collect names of items we're exporting so --base mode replaces them cleanly
    std::set<std::string> replaceTextures, replaceShaders, replaceMeshes, replaceCollisions;
    std::set<std::string> replaceLocators, replaceIntersections, replaceRoadData, replaceRoads;
    std::map<std::string, const JsonValue*> meshByName, colByName;
    bool replaceFences = false, replacePedpaths = false, replaceIntersects = false;

    auto collectNames = [&](const char* key, std::set<std::string>& dst) {
        if (const JsonValue* a = scene.Get(key))
            for (const auto& item : a->arr)
            {
                if (const JsonValue* n = item.Get("name")) dst.insert(n->AsString());
                if (const JsonValue* w = item.Get("wrapper_name")) dst.insert(w->AsString());
            }
    };
    collectNames("textures", replaceTextures);
    collectNames("shaders", replaceShaders);
    collectNames("meshes", replaceMeshes);
    collectNames("collisions", replaceCollisions);
    collectNames("locators", replaceLocators);
    collectNames("intersections", replaceIntersections);
    collectNames("road_segment_data", replaceRoadData);
    collectNames("roads", replaceRoads);
    if (const JsonValue* a = scene.Get("meshes"))
    {
        for (const auto& item : a->arr)
        {
            if (const JsonValue* dt = item.Get("dsg_type"); dt && dt->AsString() == "intersect_dsg")
                replaceIntersects = true;
            if (const JsonValue* n = item.Get("name")) meshByName[n->AsString()] = &item;
        }
    }
    if (const JsonValue* a = scene.Get("collisions"))
    {
        for (const auto& item : a->arr)
        {
            if (const JsonValue* n = item.Get("name")) colByName[n->AsString()] = &item;
        }
    }
    if (const JsonValue* f = scene.Get("fences")) replaceFences = !f->arr.empty();
    if (const JsonValue* p = scene.Get("pedpaths")) replacePedpaths = !p->arr.empty();

    std::set<std::string> patchedMeshesInPlace, patchedColsInPlace;

    std::function<void(tlDataChunk*)> patchWrapperSubchunks = [&](tlDataChunk* parent) {
        for (int i = 0; i < parent->SubChunkCount(); ++i)
        {
            tlDataChunk* sub = parent->GetSubChunk(i);
            std::string sname = sub->GetName() ? sub->GetName() : "";
            if (sub->ID() == Pure3D::Mesh::MESH && meshByName.count(sname))
            {
                JsonValue copyItem = *meshByName[sname];
                copyItem["dsg_type"] = "mesh";
                if (tlDataChunk* built = BuildMeshChunk(copyItem, bin))
                {
                    parent->RemoveSubChunk(i);
                    parent->InsertSubChunk(built, i);
                    patchedMeshesInPlace.insert(sname);
                }
            }
            else if (sub->ID() == Simulation::Collision::OBJECT && colByName.count(sname))
            {
                if (tlDataChunk* built = BuildCollisionObjectOnly(*colByName[sname]))
                {
                    parent->RemoveSubChunk(i);
                    parent->InsertSubChunk(built, i);
                    patchedColsInPlace.insert(sname);
                }
            }
            else if (sub->ID() == SRR2::ChunkID::ENTITY_DSG ||
                     sub->ID() == SRR2::ChunkID::STATIC_PHYS_DSG ||
                     sub->ID() == SRR2::ChunkID::DYNA_PHYS_DSG ||
                     sub->ID() == SRR2::ChunkID::INSTA_ENTITY_DSG ||
                     sub->ID() == SRR2::ChunkID::INSTA_STATIC_PHYS_DSG ||
                     sub->ID() == SRR2::ChunkID::INSTA_ANIM_DYNA_PHYS_DSG ||
                     sub->ID() == SRR2::ChunkID::ANIM_COLL_DSG ||
                     sub->ID() == SRR2::ChunkID::ANIM_DSG ||
                     sub->ID() == SRR2::ChunkID::ANIM_DSG_WRAPPER ||
                     sub->ID() == SRR2::ChunkID::ANIM_OBJ_DSG_WRAPPER ||
                     sub->ID() == SRR2::ChunkID::WORLD_SPHERE_DSG)
            {
                patchWrapperSubchunks(sub);
            }
        }
    };

    tlDataChunk* outChunk = new tlDataChunk();

    // If --base is provided, copy preserved chunks from base P3D
    if (!baseP3d.empty())
    {
        tlFile baseFile(new tlFileByteStream(baseP3d.c_str(), omREAD), tlFile::FROMFILE);
        if (!baseFile.IsOpen())
        {
            std::fprintf(stderr, "Error: could not open base P3D %s\n", baseP3d.c_str());
            delete outChunk;
            return 1;
        }
        tlDataChunk* baseRoot = new tlDataChunk(&baseFile);
        baseFile.Close();

        for (int i = 0; i < baseRoot->SubChunkCount(); ++i)
        {
            tlDataChunk* ch = baseRoot->GetSubChunk(i);
            std::string cname = ch->GetName() ? ch->GetName() : "";
            bool skip = false;
            bool patchInner = false;
            switch (ch->ID())
            {
                case Pure3D::Texture::TEXTURE:         skip = replaceTextures.count(cname) > 0; break;
                case Pure3D::Shader::SHADER:           skip = replaceShaders.count(cname) > 0; break;
                case Pure3D::Mesh::MESH:               skip = replaceMeshes.count(cname) > 0; break;
                case SRR2::ChunkID::ENTITY_DSG:        skip = replaceMeshes.count(cname) > 0; break;
                case SRR2::ChunkID::INTERSECT_DSG:     skip = replaceIntersects; break;
                case Simulation::Collision::OBJECT:    skip = replaceCollisions.count(cname) > 0; break;
                case SRR2::ChunkID::LOCATOR:           skip = replaceLocators.count(cname) > 0; break;
                case SRR2::ChunkID::INTERSECTION:      skip = replaceIntersections.count(cname) > 0; break;
                case SRR2::ChunkID::ROAD_SEGMENT_DATA: skip = replaceRoadData.count(cname) > 0; break;
                case SRR2::ChunkID::ROAD:              skip = replaceRoads.count(cname) > 0; break;
                case SRR2::ChunkID::FENCELINE:
                case SRR2::ChunkID::FENCE_DSG:         skip = replaceFences; break;
                case SRR2::ChunkID::PED_PATH:          skip = replacePedpaths; break;
                case SRR2::ChunkID::STATIC_PHYS_DSG:
                case SRR2::ChunkID::DYNA_PHYS_DSG:
                case SRR2::ChunkID::INSTA_ENTITY_DSG:
                case SRR2::ChunkID::INSTA_STATIC_PHYS_DSG:
                case SRR2::ChunkID::INSTA_ANIM_DYNA_PHYS_DSG:
                case SRR2::ChunkID::ANIM_COLL_DSG:
                case SRR2::ChunkID::ANIM_DSG:
                case SRR2::ChunkID::ANIM_DSG_WRAPPER:
                case SRR2::ChunkID::ANIM_OBJ_DSG_WRAPPER:
                case SRR2::ChunkID::WORLD_SPHERE_DSG:
                    patchInner = true;
                    break;
                default: break;
            }
            if (!skip)
            {
                tlDataChunk* copied = ch->Copy();
                if (patchInner) patchWrapperSubchunks(copied);
                outChunk->AppendSubChunk(copied);
            }
        }
        delete baseRoot;
    }

    int nTex = 0, nShd = 0, nMesh = 0, nCol = 0, nLoc = 0, nInt = 0, nRoad = 0, nFence = 0, nPed = 0;

    if (const JsonValue* a = scene.Get("textures"))
        for (const auto& item : a->arr)
            if (tlDataChunk* c = BuildTextureChunk(item, inDir)) { outChunk->AppendSubChunk(c); nTex++; }

    if (const JsonValue* a = scene.Get("shaders"))
        for (const auto& item : a->arr)
            if (tlDataChunk* c = BuildShaderChunk(item)) { outChunk->AppendSubChunk(c); nShd++; }

    if (const JsonValue* a = scene.Get("meshes"))
        for (const auto& item : a->arr)
        {
            std::string mname = item.Get("name") ? item.Get("name")->AsString() : "";
            if (patchedMeshesInPlace.count(mname)) { nMesh++; continue; }
            if (tlDataChunk* c = BuildMeshChunk(item, bin)) { outChunk->AppendSubChunk(c); nMesh++; }
        }

    if (const JsonValue* a = scene.Get("collisions"))
        for (const auto& item : a->arr)
        {
            std::string cname = item.Get("name") ? item.Get("name")->AsString() : "";
            if (patchedColsInPlace.count(cname)) { nCol++; continue; }
            if (tlDataChunk* c = BuildCollisionChunk(item)) { outChunk->AppendSubChunk(c); nCol++; }
        }

    if (const JsonValue* a = scene.Get("locators"))
        for (const auto& item : a->arr)
            if (tlDataChunk* c = BuildLocatorChunk(item)) { outChunk->AppendSubChunk(c); nLoc++; }

    if (const JsonValue* a = scene.Get("splines"))
        for (const auto& item : a->arr)
            outChunk->AppendSubChunk(BuildSplineChunk(item));

    if (const JsonValue* a = scene.Get("intersections"))
    {
        for (const auto& item : a->arr)
        {
            auto* ic = new tlIntersectionChunk();
            ic->SetName(item.Get("name") ? item.Get("name")->AsString().c_str() : "");
            ic->SetCentre(JsonToPoint(item.Get("centre")));
            ic->SetRadius(item.Get("radius") ? item.Get("radius")->AsFloat(10.0f) : 10.0f);
            ic->SetType(item.Get("intersection_type") ? item.Get("intersection_type")->AsULong(0) : 0);
            outChunk->AppendSubChunk(ic);
            nInt++;
        }
    }

    if (const JsonValue* a = scene.Get("road_segment_data"))
    {
        for (const auto& item : a->arr)
        {
            auto* dc = new tlRoadSegmentDataChunk();
            dc->SetName(item.Get("name") ? item.Get("name")->AsString().c_str() : "");
            dc->SetType(item.Get("segment_type") ? item.Get("segment_type")->AsULong(0) : 0);
            dc->SetNumLanes(item.Get("num_lanes") ? item.Get("num_lanes")->AsULong(2) : 2);
            dc->SetHasShoulder(item.Get("has_shoulder") ? item.Get("has_shoulder")->AsULong(0) : 0);
            dc->SetDirection(JsonToPoint(item.Get("direction"), tlPoint(0, 0, 1)));
            dc->SetTop(JsonToPoint(item.Get("top"), tlPoint(0, 0, 10)));
            dc->SetBottom(JsonToPoint(item.Get("bottom"), tlPoint(0, 0, 0)));
            outChunk->AppendSubChunk(dc);
        }
    }

    if (const JsonValue* a = scene.Get("roads"))
    {
        for (const auto& item : a->arr)
        {
            auto* rc = new tlRoadChunk();
            rc->SetName(item.Get("name") ? item.Get("name")->AsString().c_str() : "");
            rc->SetType(item.Get("road_type") ? item.Get("road_type")->AsULong(0) : 0);
            rc->SetStartIntersection(item.Get("start_intersection") ? item.Get("start_intersection")->AsString().c_str() : "");
            rc->SetEndIntersection(item.Get("end_intersection") ? item.Get("end_intersection")->AsString().c_str() : "");
            rc->SetDensity(item.Get("density") ? item.Get("density")->AsULong(0) : 0);
            rc->SetSpeed(item.Get("speed") ? item.Get("speed")->AsULong(0) : 0);
            if (const JsonValue* segs = item.Get("segments"))
            {
                for (const auto& sj : segs->arr)
                {
                    auto* sc = new tlRoadSegmentChunk();
                    sc->SetName(sj.Get("name") ? sj.Get("name")->AsString().c_str() : "");
                    sc->SetRoadSegmentData(sj.Get("data_name") ? sj.Get("data_name")->AsString().c_str() : "");
                    sc->SetHierarchyMatrix(JsonToMatrix(sj.Get("hierarchy_matrix")));
                    sc->SetScaleMatrix(JsonToMatrix(sj.Get("scale_matrix")));
                    rc->AppendSubChunk(sc);
                }
            }
            outChunk->AppendSubChunk(rc);
            nRoad++;
        }
    }

    if (const JsonValue* a = scene.Get("fences"))
    {
        for (const auto& item : a->arr)
        {
            auto* wc = new tlWallChunk();
            wc->SetStart(JsonToPoint(item.Get("start")));
            wc->SetEnd(JsonToPoint(item.Get("end")));
            wc->SetNormal(JsonToPoint(item.Get("normal"), tlPoint(0, 0, 1)));
            std::string kind = item.Get("kind") ? item.Get("kind")->AsString("fence_dsg") : "fence_dsg";
            if (kind == "fenceline")
            {
                auto* fl = new tlFenceLineChunk();
                fl->SetNumWalls(1);
                fl->AppendSubChunk(wc);
                outChunk->AppendSubChunk(fl);
            }
            else if (kind == "wall")
            {
                outChunk->AppendSubChunk(wc);
            }
            else
            {
                auto* fd = new tlFenceDSGChunk();
                fd->AppendSubChunk(wc);
                outChunk->AppendSubChunk(fd);
            }
            nFence++;
        }
    }

    if (const JsonValue* a = scene.Get("pedpaths"))
    {
        for (const auto& item : a->arr)
        {
            std::vector<tlPoint> pts;
            if (const JsonValue* pa = item.Get("points"))
                for (const auto& pt : pa->arr) pts.push_back(JsonToPoint(&pt));
            if (pts.size() >= 2)
            {
                auto* pc = new tlPedpathChunk();
                pc->SetNumPoints(static_cast<unsigned long>(pts.size()));
                pc->SetPoints(pts.data(), static_cast<int>(pts.size()));
                outChunk->AppendSubChunk(pc);
                nPed++;
            }
        }
    }

    outChunk->SortSubChunks();

    tlFile output(new tlFileByteStream(outputPath.c_str(), omWRITE), tlFile::CHUNK32);
    if (!output.IsOpen())
    {
        std::fprintf(stderr, "Error: could not open %s for writing\n", outputPath.c_str());
        delete outChunk;
        return 1;
    }

    outChunk->Write(&output);
    output.Close();
    delete outChunk;

    std::printf("Packed %s -> %s (textures:%d shaders:%d meshes:%d collisions:%d locators:%d intersections:%d roads:%d fences:%d pedpaths:%d)\n",
        inDir.c_str(), outputPath.c_str(), nTex, nShd, nMesh, nCol, nLoc, nInt, nRoad, nFence, nPed);
    return 0;
}

static void PrintUsage()
{
    std::printf(
        "p3d_bridge - SHAR / Pure3D toollib interchange CLI\n"
        "Usage:\n"
        "  p3d_bridge inspect <input.p3d>\n"
        "  p3d_bridge unpack  <input.p3d> <out_dir> [--no-textures]\n"
        "  p3d_bridge pack    <in_dir> <output.p3d> [--base <original.p3d>]\n"
    );
}

int main(int argc, char* argv[])
{
    tlDataChunk::RegisterDefaultChunks();

    if (argc < 2)
    {
        PrintUsage();
        return 1;
    }

    std::string cmd = argv[1];
    try
    {
        if (cmd == "inspect" && argc >= 3)
        {
            return CmdInspect(argv[2]);
        }
        else if (cmd == "unpack" && argc >= 4)
        {
            bool extractTex = true;
            for (int i = 4; i < argc; ++i)
            {
                if (std::strcmp(argv[i], "--no-textures") == 0) extractTex = false;
            }
            return CmdUnpack(argv[2], argv[3], extractTex);
        }
        else if (cmd == "pack" && argc >= 4)
        {
            std::string baseP3d;
            for (int i = 4; i < argc; ++i)
            {
                if (std::strcmp(argv[i], "--base") == 0 && i + 1 < argc)
                {
                    baseP3d = argv[++i];
                }
            }
            return CmdPack(argv[2], argv[3], baseP3d);
        }
        else
        {
            PrintUsage();
            return 1;
        }
    }
    catch (const std::exception& ex)
    {
        std::fprintf(stderr, "Fatal error: %s\n", ex.what());
        return 2;
    }
}
